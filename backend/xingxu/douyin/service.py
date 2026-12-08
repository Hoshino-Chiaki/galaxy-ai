"""Server-only app credentials, explicit per-account grants and private snapshots."""
import asyncio
import copy
import hashlib
import json
import threading
import time
import uuid
from pathlib import Path

from cryptography.fernet import InvalidToken
from jsonschema import Draft202012Validator
from galaxy_cli.douyin import Client, ID, PERMISSIONS, normalize, pages
from galaxy_cli.registry import ToolError
from galaxy_cli.request_cache import CachedDataset

from ..account_storage import Accounts, atomic_json, folder, locked, read_json
from ..auth import AuthFailure


from .service_keys import fingerprint, account_ids
from .pool import SharedPool


class DouyinService:
    def __init__(self, directory, cipher, *, transport=None):
        self.directory, self.cipher = Path(directory), cipher
        self.client = Client(transport=transport)
        self.accounts = Accounts(directory)
        self.pool = SharedPool(self)

    def _app_root(self, user):
        return folder(folder(self.directory / 'douyin-applications') / fingerprint(user['workspace_id']))

    def _binding_path(self, user):
        return self.accounts.path(user, 'channels/douyin') / 'connection.json'

    def _encrypt(self, value):
        return self.cipher.encrypt(json.dumps(value).encode()).decode()

    def _decrypt(self, value):
        try:
            return json.loads(self.cipher.decrypt(value.encode()))
        except (InvalidToken, ValueError, TypeError, AttributeError):
            raise AuthFailure('douyin_credential_unavailable', '抖音凭证无法解密，请重新保存。', 503) from None

    @staticmethod
    def _require(user, permission):
        # 权限点：应用配置、个人渠道配置和各类读取权限分别校验。
        if permission not in user['permissions']:
            raise AuthFailure('forbidden', '当前账号没有此抖音操作权限。', 403)

    def application(self, user):
        self._require(user, 'douyin:app:configure')
        entry=self.pool.legacy_entry(user)
        return {'configured':bool(entry),'client_key':entry['client_key'] if entry else '',
                'has_secret':bool(entry and entry.get('credentials')),
                'default_account_id':entry['default_account_id'] if entry else '',
                'shared':True,'connection_id':entry['id'] if entry else None}

    def save_application(self,user,body):
        self.pool.require_manager(user)
        entry=self.pool.legacy_entry(user)
        ids=entry['account_ids'] if entry and entry['client_key']==body['client_key'] else []
        default=body['default_account_id']
        if default not in ids:ids=[*ids,default]
        self.pool.save(user,{'name':entry['name'] if entry else '公司抖音来客',
            'client_key':body['client_key'],'client_secret':body.get('client_secret'),
            'account_ids':ids,'default_account_id':default,'enabled':True,
            **({'revision':entry['revision']} if entry else {})},entry['id'] if entry else None)
        return self.application(user)

    def summary(self,user):
        return self.pool.summary(user)

    def save_connection(self,actor,target,body):
        self.pool.require_manager(actor)
        if actor['workspace_id']!=target['workspace_id']:
            raise AuthFailure('forbidden','不能配置其他企业的账号池。',403)
        entry=self.pool.legacy_entry(actor)
        if not entry:raise AuthFailure('douyin_application_required','请先在账号池配置 APPID 和 AppSecret。',409)
        if body.get('mode','default')!='default' or body.get('client_key') or body.get('client_secret'):
            raise AuthFailure('douyin_pool_required','个人密钥模式已停用，请在公司账号池统一配置。',409)
        self.pool.save(actor,{'name':entry['name'],'client_key':entry['client_key'],
            'account_ids':body['account_ids'],'default_account_id':body.get('default_account_id'),
            'enabled':entry['enabled'],'revision':entry['revision']},entry['id'])
        return self.summary(actor)

    def disconnect(self,user):
        self.pool.require_manager(user)
        entry=self.pool.legacy_entry(user)
        if entry:
            self.pool.save(user,{**entry,'enabled':False},entry['id'])
        return self.summary(user)

    def credentials(self,user,account_id=None,connection_id=None):
        return self.pool.select(user,account_id,connection_id)

    def token(self, credentials):
        root = credentials['token_root']
        app_revision = fingerprint([credentials['client_key'], credentials['client_secret']])
        # Cross-process locking + encrypted persistent token prevent concurrent
        # refreshes invalidating one another's client_token.
        with locked(root / '.token.lock'):
            cache = read_json(root / 'token.json', {})
            if cache.get('app_revision') == app_revision and cache.get('expires_at', 0) > time.time() + 120:
                return self._decrypt(cache['credentials'])['access_token']
            data = self.client.request('/oauth/client_token/', body={'client_key': credentials['client_key'],
                                       'client_secret': credentials['client_secret'], 'grant_type': 'client_credential'})
            token, expires = data.get('access_token'), data.get('expires_in')
            if not isinstance(token, str) or not token or not isinstance(expires, int) or expires < 180:
                raise ToolError('douyin_invalid_response', '抖音未返回有效应用令牌。', 1)
            atomic_json(root / 'token.json', {'app_revision': app_revision, 'expires_at': int(time.time()) + expires,
                        'credentials': self._encrypt({'access_token': token})})
            return token

    def check(self,user,connection_id=None):
        self.pool.require_manager(user)
        if connection_id is None:
            entry=self.pool.legacy_entry(user)
        else:entry=self.pool.state(user)['entries'].get(connection_id)
        if not entry:raise AuthFailure('douyin_connection_required','共享应用尚未配置。',409)
        results=[];revision=None;deadline=time.monotonic()+60
        try:
            for merchant in entry['account_ids']:
                if time.monotonic()>deadline:raise ToolError('douyin_timeout','商户检查超时，请减少商户后重试。',1)
                credentials=self.credentials(user,merchant,entry['id']);revision=credentials['revision']
                data=self.client.request('/goodlife/v1/shop/poi/query/',token=self.token(credentials),
                    account_id=merchant,query={'account_id':merchant,'page':1,'size':1,'relation_type':0})
                if not isinstance(data.get('pois'),list):raise ToolError('douyin_invalid_response','门店接口结构无效。',1)
                if self.credentials(user,merchant,entry['id'])['revision']!=revision:
                    raise AuthFailure('douyin_connection_changed','账号池配置已变化。',409)
                results.append({'account_id':merchant,'shop_query_verified':True,'reported_total':data.get('total')})
            result={'ok':True,'status':'success','checked_at':int(time.time()),'connection_id':entry['id'],
                    'accounts':results,'notice':'只验证门店访问；各项业务能力仍须分别调用确认。'}
            self.pool.checked(user,entry['id'],revision,result)
            return result
        except (ToolError,AuthFailure) as error:
            if revision is not None:
                try:self.pool.checked(user,entry['id'],revision,{'status':'failed','checked_at':int(time.time()),'code':error.code,'message':error.message})
                except AuthFailure:pass
            raise

    def _dataset(self, name, body, credentials, frame, cancel):
        token = self.token(credentials)
        def request(path, query):
            return self.client.request(path, token=token, account_id=credentials['account_id'], query=query)
        query = {'tool': 'douyin.' + name, 'account_id': credentials['account_id'], 'input': body}
        with CachedDataset(frame, 'douyin/' + name, query, cancel=cancel) as dataset:
            summary = {'count': 0, 'pages': 0, 'complete': False, 'account_id': credentials['account_id'], 'connection_id':credentials['connection_id'], 'shared_source':True}
            try:
                for rows, progress in pages(name, body, credentials['account_id'], request, cancel=cancel, deadline=time.monotonic() + 180):
                    for row in rows:
                        dataset.append(json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode() + b'\n')
                    summary.update(progress)
                    dataset.metadata.update(summary)
                    dataset.save()
                if name == 'clues':
                    summary['phone_format'] = 'encrypted_not_decrypted'
                if name == 'products':
                    summary['coverage'] = 'official_online_list_not_complete_multi_sku_details'
                return {'data': {'summary': summary, 'file': dict(dataset.metadata)}}
            except ToolError as error:
                if not cancel.is_set():
                    dataset.metadata.update(summary, complete=False, error_code=error.code)
                    dataset.save()
                return {'error': {'code': error.code, 'message': error.message},
                        'data': {'summary': {**summary, 'complete': False}, 'file': dict(dataset.metadata)}}

    async def run(self, user, name, body, files):
        self._require(user, PERMISSIONS['douyin.' + name])
        body = normalize(name, body)
        if name == 'status':
            return {'data': self.summary(user)}
        credentials = self.credentials(user, body.get('account_id'), body.get('connection_id'))
        frame = {'cache_directory': str(files.cache(user)), 'cache_identity': {'user_id': user['id'], 'workspace_id': user['workspace_id']},
                 'cache_retention_seconds': files.retention_seconds('cache') if hasattr(files, 'retention_seconds') else 259200}
        cancel = threading.Event()
        task = asyncio.create_task(asyncio.to_thread(self._dataset, name, body, credentials, frame, cancel))
        try:
            result = await asyncio.shield(task)
            if self.credentials(user, credentials['account_id'], credentials['connection_id'])['revision'] != credentials['revision']:
                raise AuthFailure('douyin_connection_changed', '抖音绑定已变化，本次结果不返回，请重新查询。', 409)
            return result
        except asyncio.CancelledError:
            cancel.set()
            try:
                await task
            except (ToolError, OSError):
                pass
            raise
