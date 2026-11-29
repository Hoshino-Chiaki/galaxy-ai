"""Employee-owned bot participation; never fall back from personal scope errors."""
import time

from ..auth import AuthFailure


def owned(service, user, meeting_id):
    app, record = service._snapshot(user)
    meeting = record.get('meetings', {}).get(meeting_id)
    return bool(app and record.get('revision') == app['revision'] and meeting
                and meeting.get('grant_id') == record.get('grant_id')
                and meeting.get('open_id') == record.get('identity', {}).get('open_id'))


async def credentials(service, user, validate, action, body):
    target = body.get('options', {}).get('meeting-number' if action == '+meeting-join' else 'meeting-id')
    if action == '+meeting-events' and not owned(service, user, target):
        return None  # Existing employee-identity meetings keep their original route.
    required = {'feishu:read'} if action == '+meeting-events' or body.get('dry_run') else {'feishu:write', 'feishu:update'}
    current = validate()
    if isinstance(current, dict):user = current
    if not required <= set(user.get('permissions', [])):
        raise AuthFailure('permission_denied', '当前 Galaxy 账号没有该会议操作权限。', 403)
    if action != '+meeting-join' and not owned(service, user, target):
        raise AuthFailure('feishu_meeting_forbidden', '只能操作当前账号发起机器人入会并记录的会议。', 403)
    result = await service.application_credentials(user, validate, domain='vc', action=action)
    if not result.get('identity_verified'):
        raise AuthFailure('feishu_identity_unavailable', '尚未确认当前账号属于该企业应用，请补齐通讯录应用权限并重新核验。', 403)
    current = validate()
    if isinstance(current, dict):user = current
    if not required <= set(user.get('permissions', [])):
        raise AuthFailure('permission_denied', '会议操作权限已变化，请重新操作。', 403)
    if action != '+meeting-join' and not owned(service, user, target):
        raise AuthFailure('feishu_meeting_forbidden', '当前账号的会议授权记录已变化。', 403)
    return {**result, 'meeting_target': target}


def completed(service, user, body, result, credentials):
    if body.get('dry_run') or result.get('ok') is not True or result.get('error'):
        return
    action = body['action']
    if action not in ('+meeting-join', '+meeting-leave'):return
    if not service.unchanged(user, credentials):
        raise AuthFailure('feishu_connection_changed', '飞书授权已变化，会议操作可能已执行，请核对会议状态。', 409)
    if action == '+meeting-join':
        meeting = (result.get('data') or {}).get('meeting') or {}
        meeting_id = str(meeting.get('id') or '')
        if not meeting_id or not meeting_id.isascii() or not meeting_id.isdigit():
            raise AuthFailure('feishu_meeting_result_unknown', '入会请求已返回，但没有有效的 meeting.id；无法确认入会，请核对会议状态，勿盲目重试。', 502)
        update = {'grant_id': credentials['grant_id'], 'open_id': credentials['open_id'],
                  'meeting_no': credentials['meeting_target'], 'joined_at': int(time.time())}
    else:
        meeting_id = credentials['meeting_target']
        update = None
    # Merge under the repository lock; parallel joins must not lose each other.
    from .service import owner_key
    with service.repo.transaction() as state:
        app = state['apps'].get(user['workspace_id'])
        record = state['connections'].get(owner_key(user), {})
        if not app or app['revision'] != credentials['revision'] or record.get('grant_id') != credentials['grant_id']:
            raise AuthFailure('feishu_connection_changed', '飞书授权已变化，会议操作可能已执行，请核对会议状态。', 409)
        meetings = record.setdefault('meetings', {})
        if update is None:meetings.pop(meeting_id, None)
        else:meetings[meeting_id] = update
