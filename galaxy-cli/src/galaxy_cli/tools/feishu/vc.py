from ...feishu_capabilities import register_domain


def prepare(value, credentials):
    from ...registry import ToolError
    options = value.get('options', {})
    key = 'meeting-number' if value['action'] == '+meeting-join' else 'meeting-id'
    if credentials.get('identity') != 'application' or credentials.get('meeting_target') != options.get(key):
        raise ToolError('feishu_meeting_forbidden', '会议参数与服务器核验的当前账号入会记录不一致。')
    return value


def register(registry):
    register_domain(registry, 'vc')
