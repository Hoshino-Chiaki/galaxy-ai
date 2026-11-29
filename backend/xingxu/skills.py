"""Personal and workspace-shared Skills with durable read-only activation."""
import copy
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import stat
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import PurePosixPath

import yaml
from galaxy_cli.file_scope import root_directory, child_directory, source_file
from galaxy_cli.registry import ToolError
from .account_storage import atomic_json, locked, read_json
from .auth import AuthFailure
from .file_storage import FileStorage
from .personal_prompt import QUOTA_BYTES, prompt_skill_lock

PERMISSION = 'ai:chat'
MAX_INSTRUCTIONS = 64 * 1024
MAX_FILES = 256
RUNTIME_QUOTA = 512 * 1024 * 1024


class SkillFiles:
    def __init__(self, files): self.files = files

    def workspace(self, user):
        root = self.files.account_root(user)
        with root_directory(root) as parent, child_directory(parent, ['skills'], create=True): pass
        return root / 'skills'

    account_root = workspace


def relative(value):
    if (not isinstance(value, str) or not value or '\\' in value or ':' in value
        or value.startswith('/') or any(ord(c) < 32 for c in value)
        or any(p in ('', '.', '..') for p in value.split('/'))
        or len(value.encode()) > 600):
        raise AuthFailure('invalid_skill', '技能包包含无效路径。', 422)
    return PurePosixPath(value).as_posix()


class UniqueLoader(yaml.SafeLoader): pass


def unique_mapping(loader, node, deep=False):
    result = {}
    for key, value in node.value:
        key = loader.construct_object(key, deep=deep)
        if not isinstance(key, str) or key in result: raise ValueError('Duplicate or non-string key')
        result[key] = loader.construct_object(value, deep=deep)
    return result


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


def instructions(data):
    try:
        if len(data) > MAX_INSTRUCTIONS: raise ValueError()
        text = data.decode('utf-8-sig').replace('\r\n', '\n')
        if '\x00' in text or not text.startswith('---\n'): raise ValueError()
        head, body = text[4:].split('\n---\n', 1)
        # Only metadata belongs in YAML; no aliases or object constructors.
        if any(isinstance(t, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken)) for t in yaml.scan(head)): raise ValueError()
        meta = yaml.load(head, Loader=UniqueLoader)
        if not isinstance(meta, dict) or not body.strip(): raise ValueError()
        name, description = meta.get('name'), meta.get('description')
        if (not isinstance(name, str) or not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name)
            or len(name) > 64 or not isinstance(description, str)
            or not 1 <= len(description.strip()) <= 1024): raise ValueError()
        metadata = meta.get('metadata') or {}
        title = metadata.get('display_name', name) if isinstance(metadata, dict) else name
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100: raise ValueError()
        return {'name': name, 'display_name': title.strip(), 'description': description.strip()}, text
    except (ValueError, TypeError, yaml.YAMLError, UnicodeError, RecursionError):
        raise AuthFailure('invalid_skill', 'SKILL.md须包含有效UTF-8正文与YAML头，name为小写字母数字及连字符，description填写适用场景。', 422) from None


def unpack(filename, data):
    if filename.lower().endswith('.md'):
        entries = {'SKILL.md': data}
    elif filename.lower().endswith('.zip'):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                infos = archive.infolist()
                if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > QUOTA_BYTES: raise ValueError()
                entries, seen = {}, set()
                for info in infos:
                    path = relative(info.filename.rstrip('/'))
                    folded = path.casefold()
                    if folded in seen: raise ValueError()
                    seen.add(folded)
                    mode = info.external_attr >> 16
                    if stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR): raise ValueError()
                    if info.flag_bits & 1: raise ValueError()
                    if not info.is_dir(): entries[path] = archive.read(info)
        except (ValueError, OSError, RuntimeError, NotImplementedError, zipfile.BadZipFile):
            raise AuthFailure('invalid_skill', 'ZIP技能包无效、含重复/链接文件、加密文件或解压后超过25MB。', 422) from None
        if 'SKILL.md' not in entries:
            roots = {path.split('/')[0] for path in entries}
            if len(roots) == 1:
                prefix = next(iter(roots)) + '/'
                entries = {k.removeprefix(prefix): v for k, v in entries.items()}
    else:
        raise AuthFailure('invalid_skill', '请上传SKILL.md或包含SKILL.md的ZIP技能包。', 422)
    if 'SKILL.md' not in entries: raise AuthFailure('invalid_skill', '技能包根目录缺少SKILL.md。', 422)
    metadata, text = instructions(entries['SKILL.md'])
    return entries, metadata, text


class Skills(FileStorage):
    def __init__(self, files, config, prompts):
        super().__init__(SkillFiles(files), config)
        self.prompts = prompts

    @staticmethod
    def permission(user, write=False):
        if PERMISSION not in user.get('permissions', []):
            raise AuthFailure('forbidden', '当前账号没有AI技能使用权限。', 403)

    def settings(self): return {'quota_mb': 25, 'quota_bytes': QUOTA_BYTES}
    def legacy_bytes(self, user): return 0

    @contextmanager
    def state(self, user):
        with prompt_skill_lock(self.files.files, user):
            with super().state(user) as records: yield records

    def usage(self, user, records):
        result = super().usage(user, records)
        # Both stores hold the same outer lock, so reservations cannot race.
        other = read_json(self.prompts.metadata_root(user) / 'storage.json', {'files': {}})['files']
        ready = sum(r['size'] for r in other.values() if r['status'] == 'ready')
        pending = sum(r['size'] for r in other.values() if r['status'] != 'ready' and r.get('expires_at', 0) > time.time())
        result['used_bytes'] += ready
        result['reserved_bytes'] += pending
        result['available_bytes'] = max(0, QUOTA_BYTES - result['used_bytes'] - result['reserved_bytes'])
        return result

    @staticmethod
    def view(item):
        keys = ('id', 'name', 'display_name', 'description', 'enabled', 'uploaded_by', 'created_at',
                'updated_at', 'revision', 'size', 'filename', 'status', 'files', 'scope', 'activation_source')
        return {key: copy.deepcopy(item[key]) for key in keys if key in item} | {'readonly': True}

    def reserve(self, user, filename, size, *, scope='personal', **kwargs):
        if scope not in ('personal', 'shared'):
            raise AuthFailure('invalid_input', '技能范围只能选择personal或shared。', 422)
        if not filename.lower().endswith(('.md', '.zip')):
            raise AuthFailure('invalid_skill', '技能只支持Markdown或ZIP文件。', 422)
        item = super().reserve(user, filename, size)
        with self.state(user) as records:
            records[item['id']]['scope'] = scope
            records[item['id']]['uploaded_by'] = {
                'user_id': user['id'], 'account': user['username'],
                'name': user.get('display_name') or user.get('name') or user['username']}
            return self.present(records[item['id']], user)

    async def receive(self, user, identifier, size, chunks, reauthorize):
        raw = await super().receive(user, identifier, size, chunks, reauthorize)
        identifier = str(identifier)
        stage = self.files.workspace(user) / ('import-' + identifier)
        try:
            path, _ = FileStorage.resolve(self, user, identifier)
            with source_file(path.parent, path.name) as fd, os.fdopen(os.dup(fd), 'rb') as stream:
                entries, metadata, _ = unpack(raw['filename'], stream.read(QUOTA_BYTES + 1))
            total = sum(len(data) for data in entries.values())
            revision = hashlib.sha256()
            manifest = []
            stage.mkdir(mode=0o700)
            for name, data in sorted(entries.items()):
                relative(name)
                target = stage / name
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                target.write_bytes(data); target.chmod(0o600)
                digest = hashlib.sha256(data).hexdigest()
                manifest.append({'path': name, 'size': len(data), 'sha256': digest,
                                 'media_type': mimetypes.guess_type(name)[0] or 'application/octet-stream'})
                revision.update(json.dumps([name, digest], separators=(',', ':')).encode())
            fresh = reauthorize()
            self.permission(fresh, True)
            if (fresh['id'], fresh['workspace_id']) != (user['id'], user['workspace_id']): raise AuthFailure('not_found', '技能不存在。', 404)
            with self.state(user) as records:
                item = records.get(identifier)
                if not item or item.get('status') != 'ready': raise AuthFailure('upload_unavailable', '上传已取消。', 409)
                used = self.usage(user, records)
                if used['used_bytes'] + used['reserved_bytes'] - item['size'] + total > QUOTA_BYTES:
                    raise AuthFailure('storage_quota', '解压后的Skill与提示词附件合计超过25MB。', 413)
                folder = path.parent
                # No model sees a package until the complete bundle is committed.
                path.unlink()
                folder.rmdir()
                os.replace(stage, folder)
                item.update(metadata, kind='skill', enabled=True, revision=revision.hexdigest(), size=total,
                            files=manifest, path='library/' + identifier + '/SKILL.md', updated_at=int(time.time()))
                result = self.present(item, user)
            if result['scope'] == 'shared':
                self.register_shared(user, identifier)
            return result
        except BaseException:
            self.delete(user, identifier, missing_ok=True)
            raise
        finally:
            if stage.exists(): shutil.rmtree(stage)

    def shared_root(self, user):
        # Scope is derived from the live workspace identity, never request paths.
        root = self.files.files.directory
        key = hashlib.sha256(user['workspace_id'].encode()).hexdigest()
        with root_directory(root) as parent, child_directory(parent, ['skills-shared', key], create=True): pass
        return root / 'skills-shared' / key

    @contextmanager
    def shared_index(self, user):
        root = self.shared_root(user)
        with locked(root / '.index.lock'):
            path = root / 'index.json'
            value = read_json(path, {})
            before = copy.deepcopy(value)
            yield value
            if value != before: atomic_json(path, value)

    def register_shared(self, user, identifier):
        # Only a completed upload may publish its explicit shared scope.
        with self.state(user) as records:
            item = records.get(identifier)
            if not item or item.get('kind') != 'skill' or item.get('scope') != 'shared':
                raise AuthFailure('invalid_skill', '公共技能尚未完成上传。', 409)
            with self.shared_index(user) as index:
                index[identifier] = {k: user[k] for k in ('id', 'username', 'workspace_id')}

    @staticmethod
    def can_manage(item, user):
        return (item.get('uploaded_by', {}).get('user_id') == user['id'] or
                item.get('scope', 'personal') == 'shared' and user.get('role') == 'admin')

    def present(self, item, user):
        return {**self.view(item), 'scope': item.get('scope', 'personal'),
                'can_manage': self.can_manage(item, user)}

    def locate(self, user, identifier, *, enabled=False, manage=False):
        self.permission(user)
        identifier = self.identifier(identifier)
        owner = user
        with self.state(user) as records: item = copy.deepcopy(records.get(identifier))
        if item is None:
            with self.shared_index(user) as index: shared = copy.deepcopy(index.get(identifier))
            if not shared or shared.get('workspace_id') != user['workspace_id']:
                raise AuthFailure('not_found', '技能不存在或不在当前账号可见范围。', 404)
            # This identity locates the published bundle only. It is never used
            # as a tool principal, OAuth identity or channel credential owner.
            owner = {**shared, 'permissions': [PERMISSION]}
            with self.state(owner) as records: item = copy.deepcopy(records.get(identifier))
            if not item or item.get('scope') != 'shared':
                raise AuthFailure('not_found', '技能不存在或已停止共享。', 404)
        if not item or item.get('kind') != 'skill':
            raise AuthFailure('not_found', '技能不存在或不在当前账号可见范围。', 404)
        if manage and not self.can_manage(item, user):
            raise AuthFailure('forbidden', '公共技能仅上传者和管理员可管理。', 403)
        if enabled and not item['enabled']:
            raise AuthFailure('skill_disabled', '该技能已停用。', 409)
        return owner, item

    def list(self, user, scope='all'):
        self.permission(user)
        if scope not in ('all', 'personal', 'shared'):
            raise AuthFailure('invalid_input', '技能列表范围无效。', 422)
        with self.state(user) as records:
            usage = self.usage(user, records)
            items = {r['id']: copy.deepcopy(r) for r in records.values() if r.get('kind') == 'skill'}
        with self.shared_index(user) as index: shared_ids = list(index)
        for identifier in shared_ids:
            if identifier in items: continue
            try: items[identifier] = self.get(user, identifier)
            except AuthFailure as error:
                if error.code != 'not_found': raise
        rows = sorted((self.present(r, user) for r in items.values()), key=lambda r: r['created_at'], reverse=True)
        if scope != 'all': rows = [r for r in rows if r['scope'] == scope]
        return {**usage, 'skills': rows, 'personal_skills': [r for r in rows if r['scope'] == 'personal'],
                'shared_skills': [r for r in rows if r['scope'] == 'shared'], 'readonly': True}

    def get(self, user, identifier, *, enabled=False):
        return self.locate(user, identifier, enabled=enabled)[1]

    def _resource(self, owner, item, name):
        name = relative(name)
        metadata = next((r for r in item['files'] if r['path'] == name), None)
        if metadata is None: raise AuthFailure('not_found', '技能文件不存在。', 404)
        path = self.library(owner) / item['id'] / name
        try:
            with source_file(self.library(owner), item['id'] + '/' + name) as fd, os.fdopen(os.dup(fd), 'rb') as stream:
                data = stream.read(QUOTA_BYTES + 1)
            if len(data) != metadata['size'] or hashlib.sha256(data).hexdigest() != metadata['sha256']: raise ValueError()
        except (OSError, ToolError, ValueError): raise AuthFailure('skill_changed', '技能文件已变化，请重新上传。', 409) from None
        return path, metadata, data

    def resource(self, user, identifier, name='SKILL.md'):
        owner, item = self.locate(user, identifier)
        return self._resource(owner, item, name)

    def detail(self, user, identifier):
        owner, item = self.locate(user, identifier)
        _, _, data = self._resource(owner, item, 'SKILL.md')
        return {**self.present(item, user), 'instructions': data.decode('utf-8-sig')}

    def toggle(self, user, identifier, enabled):
        owner, _ = self.locate(user, identifier, manage=True)
        with self.state(owner) as records:
            item = records[str(identifier)]
            item.update(enabled=enabled, updated_at=int(time.time()))
            return self.present(item, user)

    def delete(self, user, identifier, *, missing_ok=False):
        self.permission(user, True)
        identifier = self.identifier(identifier)
        if missing_ok:
            # Import failure cleanup is restricted to the uploader's own ticket.
            owner = user
        else:
            owner, _ = self.locate(user, identifier, manage=True)
        with self.state(owner) as records:
            item = records.get(identifier)
            if not item and not missing_ok: raise AuthFailure('not_found', '技能不存在。', 404)
            folder = self.library(owner) / identifier
            if folder.is_symlink(): raise AuthFailure('invalid_skill', '技能目录无效。', 409)
            if folder.exists(): shutil.rmtree(folder)
            records.pop(identifier, None)
            if item and item.get('scope') == 'shared':
                with self.shared_index(user) as index: index.pop(identifier, None)
        return {'ok': True}

    def run_root(self, user, conversation):
        conversation = self.identifier(conversation)
        root = self.files.workspace(user)
        with root_directory(root) as parent, child_directory(parent, ['runs', conversation], create=True): pass
        return root / 'runs' / conversation

    def delete_run(self, user, conversation):
        root = self.run_root(user, conversation)
        with prompt_skill_lock(self.files.files, user):
            shutil.rmtree(root)

    def active(self, user, conversation):
        return read_json(self.run_root(user, conversation) / 'policy.json', {'active': {}})['active']

    def activate(self, user, conversation, identifier, *, source='auto'):
        owner, item = self.locate(user, identifier, enabled=True)
        # Capture the authorized bundle before locking the reader's account.
        # Two users activating each other's public Skills cannot deadlock.
        contents = {}
        if item['id'] not in self.active(user, conversation):
            with self.state(owner) as records:
                current = records.get(item['id'])
                if not current or current.get('revision') != item['revision'] or not current['enabled']:
                    raise AuthFailure('skill_changed', '技能已变化，请刷新后重试。', 409)
                contents = {entry['path']: self._resource(owner, item, entry['path'])[2] for entry in item['files']}

        root = self.run_root(user, conversation)
        # Account-wide lock bounds copies and serializes activation with imports.
        with prompt_skill_lock(self.files.files, user):
            with locked(root / '.policy.lock'):
                state = read_json(root / 'policy.json', {'active': {}})
                if item['id'] in state['active']:
                    saved = state['active'][item['id']]
                    if saved['revision'] != item['revision']: raise AuthFailure('skill_changed', '当前对话已固定旧技能版本，请另开对话使用新版。', 409)
                else:
                    runs = self.files.workspace(user) / 'runs'
                    used = sum(p.stat().st_size for p in runs.rglob('*') if p.is_file() and not p.is_symlink())
                    if used + item['size'] > RUNTIME_QUOTA: raise AuthFailure('skill_cache_quota', '本账号技能运行缓存超过512MB，请清理旧对话。', 413)
                    destination = root / item['id']
                    stage = root / ('stage-' + uuid.uuid4().hex)
                    stage.mkdir(mode=0o700)
                    try:
                        for entry in item['files']:
                            data = contents[entry['path']]
                            target = stage / entry['path']
                            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                            target.write_bytes(data); target.chmod(0o600)
                        if destination.exists(): shutil.rmtree(destination)
                        os.replace(stage, destination)
                        state['active'][item['id']] = {**self.view(item), 'scope': item.get('scope', 'personal'), 'activation_source': source}
                        atomic_json(root / 'policy.json', state)
                    finally:
                        if stage.exists(): shutil.rmtree(stage)
                if source == 'user' and state['active'][item['id']].get('activation_source') != 'user':
                    state['active'][item['id']]['activation_source'] = 'user'
                    atomic_json(root / 'policy.json', state)
                saved = copy.deepcopy(state['active'][item['id']])
                root.touch()
        instruction = (root / item['id'] / 'SKILL.md').read_text(encoding='utf-8-sig')
        return {'skill': self.present(saved, user), 'instructions': instruction, 'readonly': True,
                'resources': [{**entry, 'read_path': '/account-skills/' + item['id'] + '/' + entry['path']}
                              for entry in item['files'] if entry['path'] != 'SKILL.md']}

    def messages(self, user, conversation):
        if PERMISSION not in user.get('permissions', []): return []
        rows = self.list(user)['skills']
        active = self.active(user, conversation)
        catalog = [{k: row[k] for k in ('id', 'name', 'display_name', 'description', 'uploaded_by', 'scope')}
                   for row in rows if row['enabled']]
        if not catalog and not active: return []
        payload = {'available_skills': catalog, 'active': list(active), 'readonly': bool(active),
                   'user_selected': [key for key, row in active.items() if row.get('activation_source') == 'user']}
        text = ('【本账号Skills目录】只在用户任务与技能用途匹配时，先调用skill.use加载对应skill_id，再执行。'
                '不得根据名称猜流程，不要每轮加载所有技能和附件。目录包括本公司公共技能和本人的个人技能，其他人的个人技能不可用。同名技能按真实ID区分，不按名称猜测。用户通过@或选择器明确指定的技能（user_selected）优先执行，不擅自替换为其他技能；缺少条件时再澄清。'
                '启用Skill后当前对话持续只读，暂停、压缩或换模型都不能取消限制。'
                '只允许读取业务数据和处理本人本地结果，不能改业务系统或发送消息；需要写业务时另开普通对话。'
                '技能附件仅按当前步骤需要读取，示例文件不是当期数据。\n' + json.dumps(payload, ensure_ascii=False))
        # Restore only activated instructions, not every uploaded attachment.
        for identifier in active:
            result = self.activate(user, conversation, identifier)
            text += '\n【本对话已加载技能】\n' + json.dumps(result, ensure_ascii=False)
        return [{'role': 'system', 'content': text}]
