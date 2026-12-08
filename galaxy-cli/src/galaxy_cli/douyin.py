"""Read-only Douyin Life APIs. Application secrets remain in the backend."""
import copy
import hashlib
import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import httpx
from jsonschema import Draft202012Validator

from .registry import ToolError
from . import douyin_read as extended

BASE = 'https://open.douyin.com'
PATHS = {
    'shops': '/goodlife/v1/shop/poi/query/',
    'orders': '/goodlife/v1/trade/order/query/',
    'products': '/goodlife/v1/goods/product/online/query/',
    'clues': '/goodlife/v1/open_api/crm/clue/query/',
}
PERMISSIONS = {'douyin.status': 'douyin:read', 'douyin.shops': 'douyin:shop:read',
               'douyin.orders': 'douyin:order:read', 'douyin.products': 'douyin:product:read',
               'douyin.clues': 'douyin:clue:read'}
ID = {'type': 'string', 'pattern': r'^[0-9]{1,32}$'}
DATE = {'type': 'string', 'pattern': r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$'}


def schema(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


COMMON = {'connection_id': {'type':'string','pattern':r'^[0-9a-fA-F-]{36}$'}, 'account_id': ID, 'all_pages': {'type': 'boolean', 'default': True}}
INPUTS = {
    'status': schema({}),
    'shops': schema({**COMMON, 'relation_type': {'type': 'integer', 'enum': [0, 1, 2]}}),
    'orders': schema({**COMMON, 'start_time': DATE, 'end_time': DATE,
                      'time_type': {'type': 'string', 'enum': ['create', 'update'], 'default': 'create'},
                      'order_id': ID, 'ext_order_id': {'type': 'string', 'minLength': 1, 'maxLength': 128},
                      'order_status': {'type': 'integer', 'enum': [0, 1, 100, 101, 150, 200, 201]}}),
    'products': schema({**COMMON, 'product_name': {'type': 'string', 'minLength': 1, 'maxLength': 30},
                        'status': {'type': 'integer', 'enum': [1, 2, 3]}}),
    'clues': schema({**COMMON, 'start_time': DATE, 'end_time': DATE}, ['start_time', 'end_time']),
}
OUTPUT = {'type': 'object'}
DESCRIPTIONS = {
    'status': '查看本人抖音来客配置和获准商户范围，不校验实时在线，不返回密钥。先查看本工具确定account_id；仅一个获准商户时自动使用，多商户须沿用明确范围或用interaction.ask询问，不能自行选全部。',
    'shops': '抖音来客门店查询。只读本人绑定商户，relation_type默认0认领，可选1关联、2挂靠。服务端自动分页，原始门店/商户/POI信息保存本人JSONL缓存，返回真实路径和完整性摘要。',
    'orders': '抖音来客普通团购订单查询（不是职人/预约专用接口）。按start_time/end_time北京时间YYYY-MM-DD HH:mm:ss查询，默认create下单时间；显式time_type=update才用更新时间。按order_id或ext_order_id补查原单时不附加时间范围。日期查询和单号查询二选一，不传凭证。all_pages默认true，服务端自动分页/游标，不能用Python重复逐页请求；false只取一页且完整性为false。结果含订单原始字段，金额单位不自行猜测。',
    'products': '查询抖音来客商户线上商品列表，自研商家goods_query_type=2，由服务端自动游标分页。仅官方可查商品，最多10000条；多SKU商品的SKU可能不返回，不把缺失当0。可按product_name和status筛选，结果在本人缓存。',
    'clues': '查询抖音来客客资线索（需life.crm.clue.query，自研商家）。必填start_time/end_time，北京时间，跨度最多365天，仅支持近2年，最新约6分钟可能延迟，建议截止时间早10分钟。自动分页，官方最多10000条，达到上限会明确标注未完整，须缩小时间范围。telephone/enc_telephone是加密联系方式，当前保留原始密文，不能当作明文电话。只返回本人缓存路径及摘要，不在聊天展开客户资料。',
}


PATHS.update(extended.PATHS)
PERMISSIONS.update(extended.PERMISSIONS)
INPUTS.update(extended.schemas(COMMON,DATE,schema))
DESCRIPTIONS.update(extended.DESCRIPTIONS)
for _name in ('shops','orders','products','clues'):
    DESCRIPTIONS[_name]=extended.PREFIX+DESCRIPTIONS[_name].replace('本人绑定商户','公司共享商户').replace('本人获准商户','公司共享商户')
DESCRIPTIONS['status']='查看当前账号可使用的公司共享抖音应用和绑定商户；只返回连接ID、名称、商户范围和权限，不返回密钥。共享不等于有工具权限；多应用或多商户必须先确认范围，单一选项免询问。'


def normalize(name, body):
    if name not in INPUTS or not Draft202012Validator(INPUTS[name]).is_valid(body):
        raise ToolError('invalid_input', '参数无效，请先查看 galaxy-cli help douyin.' + name + '。')
    body = copy.deepcopy(body)
    if any(isinstance(v,str) and (v!=v.strip() or any(ord(c)<32 for c in v)) for v in body.values()):
        raise ToolError('invalid_input','参数不能含控制字符或首尾空白。')
    if name in extended.PATHS:
        body.setdefault('all_pages',True)
        return extended.normalize(name,body)
    if name == 'status':
        return body
    body.setdefault('all_pages', True)
    if name == 'shops':
        body.setdefault('relation_type', 0)
    if name in ('orders', 'clues'):
        start, end = body.get('start_time'), body.get('end_time')
        dates = bool(start or end)
        detail = bool(body.get('order_id') or body.get('ext_order_id'))
        if bool(start) != bool(end) or name == 'orders' and (dates == detail or body.get('order_id') and body.get('ext_order_id')):
            raise ToolError('invalid_input', '订单需传完整起止时间或一个订单号；单号补查不附加日期。')
        if dates:
            try:
                a, b = (datetime.strptime(x, '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone(timedelta(hours=8))) for x in (start, end))
            except ValueError:
                raise ToolError('invalid_input', '日期必须是有效的北京时间。') from None
            if a > b or name == 'clues' and b - a > timedelta(days=365):
                raise ToolError('invalid_input', '起止日期无效；线索查询跨度不能超过365天。')
        if name == 'orders':
            body.setdefault('time_type', 'create')
    return body


def checked(payload, secrets=()):
    if not isinstance(payload, dict):
        raise ToolError('douyin_invalid_response', '抖音返回结构无效，不能当作没有数据。', 1)
    for field, key in (('extra', 'error_code'), ('data', 'error_code'), ('BaseResp', 'StatusCode')):
        section = payload.get(field, {})
        if not isinstance(section, dict):
            raise ToolError('douyin_invalid_response', '抖音返回结构无效。', 1)
        code = section.get(key, 0)
        if code not in (0, '0', None):
            text = str(section.get('description') or section.get('StatusMessage') or '抖音接口拒绝请求。')
            for secret in secrets:
                if secret:
                    text = text.replace(secret, '[已隐藏凭证]')
            category = {'2190004': 'douyin_capability_required', '2119005': 'douyin_authorization_required',
                        '2190002': 'douyin_token_invalid', '2190008': 'douyin_token_expired',
                        '2119003': 'douyin_rate_limited', '2119010': 'douyin_api_offline'}.get(str(code), 'douyin_api_error')
            raise ToolError(category, f'抖音错误 {code}：{text[:240]}', 1, details={'upstream_code': str(code)})
    if not isinstance(payload.get('data'), dict):
        raise ToolError('douyin_invalid_response', '抖音返回结构无效，不能当作没有数据。', 1)
    return payload['data']


class Client:
    def __init__(self, *, transport=None):
        self.transport = transport

    def request(self, path, *, token=None, account_id=None, query=None, body=None):
        if path not in (*PATHS.values(), '/oauth/client_token/'):
            raise ToolError('douyin_path_denied', '只允许已登记的抖音只读接口。', 1)
        headers = {'content-type': 'application/json', 'log_id': uuid.uuid4().hex}
        if token:
            headers['access-token'] = token
        if account_id:
            headers['Rpc-Transit-Life-Account'] = account_id
        secrets = [token, (body or {}).get('client_secret')]
        try:
            with httpx.Client(transport=self.transport, timeout=20, follow_redirects=False) as client:
                with client.stream('POST' if body is not None else 'GET', BASE + path, headers=headers, params=query, json=body) as response:
                    if response.status_code != 200:
                        raise ToolError('douyin_http_error', f'抖音接口HTTP {response.status_code}，未取得数据。', 1)
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > 8 * 1024 * 1024:
                            raise ToolError('douyin_response_limit', '单页响应过大，请缩小查询范围。', 1)
                        chunks.append(chunk)
                    payload = json.loads(b''.join(chunks))
        except httpx.TimeoutException:
            raise ToolError('douyin_timeout', '抖音请求超时，请稍后重试。', 1) from None
        except httpx.HTTPError:
            raise ToolError('douyin_unavailable', '暂时无法连接抖音开放平台。', 1) from None
        except (ValueError, UnicodeError):
            raise ToolError('douyin_invalid_response', '抖音未返回有效JSON。', 1) from None
        return checked(payload, secrets)


def pages(name, body, account_id, request, *, cancel=None, deadline=None):
    """Yield validated pages and authoritative completion; never hide a cap."""
    body = normalize(name, body)
    if name in extended.PATHS:
        yield from extended.pages(name,body,account_id,request,cancel=cancel,deadline=deadline)
        return
    query = {'account_id': account_id}
    if name == 'shops':
        query.update(page=1, size=50, relation_type=body['relation_type'])
        key, limit = 'pois', 50
    elif name == 'orders':
        query.update(page_num=1, page_size=100, cursor='0')
        key, limit = 'orders', 100
        for field in ('order_id', 'ext_order_id', 'order_status'):
            if field in body:
                query[field] = body[field]
        if 'start_time' in body:
            for field, suffix in (('start_time', 'start_time'), ('end_time', 'end_time')):
                dt = datetime.strptime(body[field], '%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone(timedelta(hours=8)))
                query[f'{"create_order" if body["time_type"] == "create" else "update_order"}_{suffix}'] = int(dt.timestamp())
    elif name == 'products':
        query.update(count=50, goods_query_type=2)
        key, limit = 'products', 50
        for field in ('product_name', 'status'):
            if field in body:
                query[field] = body[field]
    else:
        query.update(page=1, page_size=100, start_time=body['start_time'], end_time=body['end_time'])
        key, limit = 'clue_data', 100
    seen, count, hashes = set(), 0, set()
    for page in range(1, 10001):
        if cancel is not None and cancel.is_set():
            raise ToolError('interrupted', '抖音查询已取消，部分结果不是完整数据。', 1)
        if deadline is not None and time.monotonic() > deadline:
            raise ToolError('douyin_timeout', '抖音批量查询达到时限，请缩小日期范围。', 1)
        data = request(PATHS[name], query)
        rows = data.get(key)
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ToolError('douyin_invalid_response', '抖音缺少预期明细数组，不能视为零条结果。', 1)
        digest = hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        if rows and digest in hashes:
            raise ToolError('douyin_pagination_stalled', '抖音重复返回同一页，查询未完整。', 1)
        hashes.add(digest)
        count += len(rows)
        if name == 'clues':
            pagination = data.get('page', {})
            if not isinstance(pagination, dict):
                raise ToolError('douyin_invalid_response', '线索分页结构无效。', 1)
            total = pagination.get('total')
        else:
            total = data.get('total')
        if isinstance(total, bool) or not isinstance(total, int) or total < 0:
            total = None
        if total is not None and count > total:
            raise ToolError('douyin_pagination_changed', '查询期间总数发生变化，请重新核对快照。', 1)
        more = data.get('has_more')
        after = data.get('search_after') or {}
        if name == 'orders' and not isinstance(after, dict):
            raise ToolError('douyin_invalid_response', '订单游标结构无效。', 1)
        cursor = data.get('next_cursor') if name == 'products' else after.get('CursorValue') if name == 'orders' else None
        if not rows and more is True:
            raise ToolError('douyin_pagination_incomplete', '抖音返回空页但仍声明有后续数据，查询未完整。', 1)
        if isinstance(cursor, list):
            cursor = ','.join(map(str, cursor))
        complete = (more is False or total is not None and count == total or len(rows) < limit and more is not True
                    or name == 'orders' and not cursor and more is not True)
        if complete and total is not None and count != total:
            raise ToolError('douyin_pagination_incomplete', '抖音明细数未达到返回总数，不能当作完整数据。', 1)
        reason = None
        if not complete and not body['all_pages']:
            reason = 'single_page_requested'
        if not complete and count >= 10000 and (name in ('products', 'clues') or name == 'orders' and not cursor):
            reason = 'upstream_10000_limit_split_date_range'
        if not complete and name == 'products' and not cursor:
            raise ToolError('douyin_pagination_stalled', '商品分页缺少next_cursor，查询未完整。', 1)
        yield rows, {'count': count, 'pages': page, 'total': total, 'complete': complete, 'incomplete_reason': reason}
        if complete or reason:
            return
        if cursor:
            if str(cursor) in seen:
                raise ToolError('douyin_pagination_stalled', '抖音分页游标没有推进，查询未完整。', 1)
            seen.add(str(cursor))
            query['cursor'] = str(cursor)
        if name in ('shops', 'clues'):
            query['page'] += 1
        # Orders always use cursor mode; page_num stays 1, avoiding the
        # documented page_num*page_size <=10000 offset pagination ceiling.
        if cancel is not None:
            cancel.wait(.08)
        else:
            time.sleep(.08)
    raise ToolError('douyin_page_limit', '达到分页保护上限，查询未完整。', 1)


def invoke(name, arguments):
    # The DSH galaxy-cli gateway dispatches in the backend; no app secret or
    # identity override is accepted from a CLI pipe or a model-written script.
    normalize(name, arguments)
    raise ToolError('server_context_required', '请通过本人Galaxy会话的galaxy-cli网关调用抖音工具。', 1)
