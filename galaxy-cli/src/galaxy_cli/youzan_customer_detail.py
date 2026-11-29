"""Current CRM customer detail through the already validated customer page context."""
from .registry import ToolError
from .youzan_segment.client import SegmentClient

BASE = '/crm/member/customer/api/manage/'
PATHS = {'customer': BASE + 'baseBlockInfo',
         'relations': BASE + 'get-relation-person-list',
         'behavior': BASE + 'get-personal-recommend-config-and-all-behavior'}


def read_customer(credentials, arguments):
    client = SegmentClient(credentials)
    query = {'accountId': arguments['account_id'], 'accountType': arguments['account_type']}

    def read(section, params):
        try:
            return client._api('GET', PATHS[section], params=params, full_response=True)
        except ToolError as error:
            message = error.message.replace('客户分群', '客户详情').replace('导出字段配置', '客户页面').replace('导出字段', '客户页面')
            raise ToolError(error.code, client.redact(message), error.exit_code) from None

    main = read('customer', query)
    result = {'customer': main}
    if main.get('code') != 0:
        return client.redact(result)
    if not isinstance(main.get('data'), dict) or not isinstance(main['data'].get('baseInfo'), dict):
        raise ToolError('invalid_customer_response', '客户详情缺少有效基本信息，不能按空客户处理。', 1)
    base = main['data']['baseInfo']
    user_id = base.get('userId')
    if user_id is None and arguments['account_type'] == 1:
        user_id = arguments['account_id']
    for section, params in [('relations', {'userId': user_id}), ('behavior', query)]:
        if section == 'relations' and user_id is None:
            result[section] = {'error': {'code': 'customer_id_unavailable', 'message': '主详情未提供关系人查询所需的 userId。'}}
            continue
        try:
            result[section] = read(section, params)
        except ToolError as error:
            result[section] = {'error': {'code': error.code, 'message': error.message}}
    return client.redact(result)
