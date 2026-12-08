"""The built-in, explicitly selected shortcut to a private request conversation."""
import hashlib
import re
from pathlib import Path

from ..auth import AuthFailure
from . import conversations

SKILL_ID = 'a8934bc5-966d-5f2b-8d22-d801d3ad5c03'
PACKAGE = Path(__file__).resolve().parents[3] / 'skill-packages' / 'request-discussion' / 'SKILL.md'
PERMISSIONS = {'ai:chat', conversations.READ, conversations.CREATE}
REQUEST = re.compile(r'(?:请\s*)?(?:帮我|我想要?|我要|我需要)?\s*(?:对|给|向)\s*(.+?)\s*'
                     r'(?:发布|发起|发送|发个|提出|提个|安排|布置)\s*(?:一[个项条]\s*)?'
                     r'(?:需求(?:[/／]?任务|讨论|会话)?|任务(?:[/／]?需求|讨论|会话)?|协助(?:请求)?|讨论)')
OPEN = re.compile(r'(?:请|帮我)?\s*(?:打开|进入)\s*(?:和|与)?\s*(.+?)\s*的?(?:需求会话|需求讨论)')
IDENTIFIED = re.compile(r'([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\s*(?:对|给|向)[他她]\s*发起(?:需求)?讨论')


def available(user):
    return PERMISSIONS <= set(user.get('permissions', ()))


def entry(user):
    if not available(user):
        raise AuthFailure('not_found', '技能不存在或当前账号没有发起需求的权限。', 404)
    from ..skills import instructions
    data = PACKAGE.read_bytes()
    metadata, _ = instructions(data)
    digest = hashlib.sha256(data).hexdigest()
    return {**metadata, 'id': SKILL_ID, 'kind': 'skill', 'scope': 'shared', 'readonly': True,
            'activated_as_shortcut': True, 'enabled': True, 'can_manage': False, 'status': 'ready',
            'filename': 'SKILL.md', 'size': len(data), 'created_at': 0, 'updated_at': 0, 'revision': digest,
            'uploaded_by': {'user_id': 'system', 'account': 'galaxy', 'name': 'Galaxy 内置'},
            'files': [{'path': 'SKILL.md', 'size': len(data), 'sha256': digest, 'media_type': 'text/markdown'}]}


def person_input(text, *, selected):
    text = text.strip().rstrip('。！？!?')
    match = REQUEST.fullmatch(text) or OPEN.fullmatch(text) or (IDENTIFIED.fullmatch(text) if selected else None)
    if not match and not selected:
        return None
    name = (match[1] if match else text).strip().strip('「」“”\"\'').strip()
    if (not re.fullmatch(r'@?[\w .·-]{1,100}', name)
            or name in {'你好', '您好', '执行所选技能', '运行所选技能', '执行这个技能', '发起讨论', '发起需求讨论', '他', '她', '对方'}):
        return ''
    return name.removeprefix('@')


def open_for(user, query):
    if not query:
        return '请告诉我接收人的 Galaxy 账号或姓名。', None
    return conversations.open_for_person(user, query)
