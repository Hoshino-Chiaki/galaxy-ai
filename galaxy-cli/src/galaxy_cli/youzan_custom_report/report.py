"""Compile selections only after the platform confirms their compatibility."""
import copy
import datetime as dt

from jsonschema import Draft202012Validator

from ..contracts.tabular import ERROR, ROWS, TABLE_FILE
from ..registry import ToolError
from .catalog import compact_catalog, definitions, snapshot

DIMENSIONS = definitions('dimensions')
METRICS = definitions('metrics')
FILTER_IDS = [row['dimensionId'] for row in snapshot()['filter_fields']]
IDS = lambda values: {'type': 'array', 'items': {'type': 'integer', 'enum': list(values)},
                      'uniqueItems': True, 'maxItems': len(values)}
SELECTION = {
    'start_date': {'type': 'string', 'pattern': r'^\d{4}-\d{2}-\d{2}$'},
    'end_date': {'type': 'string', 'pattern': r'^\d{4}-\d{2}-\d{2}$'},
    'dimension_ids': IDS(DIMENSIONS),
    'metric_ids': {**IDS(METRICS), 'minItems': 1},
}
JOB_ID = {'type': 'string', 'pattern': '^[0-9a-f]{32}$'}
WAIT = {'type': 'integer', 'minimum': 0, 'maximum': 30, 'default': 10}
FILTER = {'type': 'object', 'properties': {
    'dimension_id': {'type': 'integer', 'enum': FILTER_IDS},
    'operator': {'const': 'EQUAL'},
    'values': {'type': 'array', 'minItems': 1, 'maxItems': 5000, 'uniqueItems': True,
               'items': {'type': 'string', 'minLength': 1, 'maxLength': 160}}},
    'required': ['dimension_id', 'operator', 'values'], 'additionalProperties': False}
INPUT = {'type': 'object', 'oneOf': [
    {'type': 'object', 'properties': {'action': {'const': 'catalog'}},
     'required': ['action'], 'additionalProperties': False},
    {'type': 'object', 'properties': {'action': {'const': 'prepare'}, **SELECTION},
     'required': ['action', *SELECTION], 'additionalProperties': False},
    {'type': 'object', 'properties': {'action': {'enum': ['validate', 'preview']}, **SELECTION,
                                     'filters': {'type': 'array', 'maxItems': len(FILTER_IDS), 'items': FILTER}},
     'required': ['action', *SELECTION, 'filters'], 'additionalProperties': False},
    {'type': 'object', 'properties': {'action': {'const': 'export'}, **SELECTION,
                                     'filters': {'type': 'array', 'maxItems': len(FILTER_IDS), 'items': FILTER},
                                     'request_id': JOB_ID, 'wait_seconds': WAIT},
     'required': ['action', *SELECTION, 'filters', 'request_id'], 'additionalProperties': False},
    {'type': 'object', 'properties': {'action': {'const': 'resume'}, 'job_id': JOB_ID, 'wait_seconds': WAIT},
     'required': ['action', 'job_id'], 'additionalProperties': False},
    {'type': 'object', 'properties': {'action': {'const': 'cleanup'}, 'job_id': JOB_ID},
     'required': ['action', 'job_id'], 'additionalProperties': False},
]}
OUTPUT = {'type': 'object', 'properties': {'code': {'const': 0}, 'data': {'type': 'object', 'properties': {
    'catalog_version': {'type': 'string'}, 'dimensions': {'type': 'array'}, 'metrics': {'type': 'array'},
    'status': {'type': 'string'}, 'valid': {'type': 'boolean'}, 'complete': {'type': 'boolean'},
    'aggregation': {'const': 'daily'}, 'selection': {'type': 'object', 'properties': SELECTION},
    'output_fields': {'type': 'array', 'description': 'prepare 本次选择的业务字段，实际文件列名见 file.columns。',
                      'items': {'type': 'object', 'properties': {
                          'kind': {'enum': ['dimension', 'metric']}, 'id': {'type': 'integer'},
                          'name': {'type': 'string'}, 'code': {'type': 'string'},
                          'format': {'type': 'string'},
                      }}},
    'compatible_dimension_ids': {'type': 'array', 'items': {'type': 'integer'}},
    'compatible_metric_ids': {'type': 'array', 'items': {'type': 'integer'}},
    'available_filters': {'type': 'array'}, 'errors': {'type': 'array', 'items': ERROR},
    'columns': {'type': 'object', 'description': 'preview 的平台列定义。'},
    'rows': {'type': 'array', 'maxItems': 10}, 'row_count': ROWS,
    'job_id': JOB_ID, 'cleanup': {'type': 'string'}, 'error': ERROR, 'cleanup_error': ERROR,
    'file': TABLE_FILE,
}}}, 'required': ['code', 'data'], 'additionalProperties': False}


def normalize(arguments):
    if not isinstance(arguments, dict) or not Draft202012Validator(INPUT).is_valid(arguments):
        raise ToolError('invalid_input', '请按说明使用 catalog、prepare、validate、preview、export、resume 或 cleanup；不接受 URL、凭证或原生报表参数。')
    args = copy.deepcopy(arguments)
    if args['action'] == 'catalog': return args
    if args['action'] in ('export', 'resume'): args.setdefault('wait_seconds', 10)
    if args['action'] in ('resume', 'cleanup'): return args
    try:
        start, end = [dt.date.fromisoformat(args[key]) for key in ('start_date', 'end_date')]
        if start > end: raise ValueError()
    except ValueError:
        raise ToolError('invalid_input', '日期必须为有效 YYYY-MM-DD，开始不晚于结束。') from None
    seen = set()
    for value in args.get('filters', []):
        identifier = value['dimension_id']
        if identifier in seen or any(v != v.strip() or any(ord(c) < 32 for c in v) for v in value['values']):
            raise ToolError('invalid_input', '同一筛选字段只能提交一次，多个值放在 values；值不能包含控制字符或首尾空格。')
        seen.add(identifier)
        if identifier == 426 and any(not v.isascii() or not v.isdecimal() or len(v) > 20 or v.startswith('0') for v in value['values']):
            raise ToolError('invalid_input', '店铺筛选值必须为 prepare 返回的店铺 ID 字符串。')
    return args


def payload(args):
    data = snapshot()
    return {
        'businessLine': 'retail', 'dateColumnId': 422,
        'reportCnName': '店铺默认报表模板', 'reportEnName': 'kdt_default_report', 'reportTemplateId': 18,
        'reportConfig': {'dimensionList': data['dimensions'], 'indexList': data['metrics'],
                         'dimensionFilterList': data['filter_fields']},
        'periodConfig': [{'businessDay': False, 'businessDayDesc': '自然日', 'dateColumn': 'par',
                          'dateRangeDescList': ['昨天', '近7天', '近30天', '近60天'],
                          'dateRangeList': [1, 7, 30, 60], 'dateType': 1, 'dateTypeDesc': '日'},
                         {'businessDay': False, 'businessDayDesc': '自然日', 'dateColumn': 'weekly',
                          'dateRangeDescList': ['上周', '近4周', '近8周'],
                          'dateRangeList': [1, 4, 8], 'dateType': 2, 'dateTypeDesc': '周'},
                         {'businessDay': False, 'businessDayDesc': '自然日', 'dateColumn': 'monthly',
                          'dateRangeDescList': ['上个月', '近3个月', '近6个月', '近12个月'],
                          'dateRangeList': [1, 3, 6, 12], 'dateType': 3, 'dateTypeDesc': '月'}],
        'periodType': 1, 'reportTitle': 'Galaxy自助取数预览', 'reportName': 'Galaxy自助取数预览',
        'caculateTime': 1, 'dateType': 1, 'businessDay': False, 'summaryType': 1,
        'beginDate': args['start_date'].replace('-', ''), 'endDate': args['end_date'].replace('-', ''),
        'kdtIdList': [], 'dimensionIdList': args['dimension_ids'], 'indexIdList': args['metric_ids'],
        'dimensionFilterList': [], 'dimExtendFieldMap': {},
    }


def metadata(client, args):
    # The observed option requests identify the template with both id fields.
    data = client.api('meta', body={**payload(args), 'id': 18})
    if not isinstance(data, dict):
        raise ToolError('invalid_upstream_response', '自助取数未提供有效组合选项。', 1)
    for key, identifier in [('dimensionList', 'id'), ('indexList', 'id'), ('dimensionFilterList', 'dimensionId')]:
        values = data.get(key)
        if (not isinstance(values, list) or any(not isinstance(row, dict) or type(row.get(identifier)) is not int for row in values)
                or len({row[identifier] for row in values}) != len(values)):
            raise ToolError('invalid_upstream_response', '自助取数返回的维度、指标或筛选字段不完整。', 1)
    return data


def shops(client):
    options = {}
    for page in range(1, 101):
        data = client.api('shops', params={'page_no': page, 'page_size': 20, 'type': 0})
        if (not isinstance(data, dict) or not isinstance(data.get('items'), list)
                or type(data.get('hasNext')) is not bool):
            raise ToolError('invalid_upstream_response', '店铺筛选选项分页格式异常，不能使用部分名单。', 1)
        before = len(options)
        for row in data['items']:
            if (not isinstance(row, dict) or type(row.get('kdtId')) is not int or row['kdtId'] <= 0
                    or not isinstance(row.get('shopName'), str) or not row['shopName']):
                raise ToolError('invalid_upstream_response', '店铺筛选选项格式异常。', 1)
            options[str(row['kdtId'])] = {'value': str(row['kdtId']), 'label': row['shopName']}
        if not data['hasNext']: return list(options.values())
        if len(options) == before:
            raise ToolError('invalid_upstream_response', '店铺筛选分页未前进，未返回不完整名单。', 1)
    raise ToolError('options_limit', '店铺筛选选项超出分页上限，未返回不完整名单。', 1)


def compatibility(args, meta):
    errors = []
    for name, key, fixed in [('dimension_ids', 'dimensionList', DIMENSIONS), ('metric_ids', 'indexList', METRICS)]:
        available = {row['id']: row for row in meta[key]}
        for identifier in args[name]:
            row = available.get(identifier)
            code = 'fieldCode' if name == 'dimension_ids' else 'indexName'
            if row is None:
                errors.append({'code': 'incompatible_combination', 'field': name, 'id': identifier,
                               'message': '有赞未允许所选维度、指标组合；不能删除条件后继续。'})
            elif row.get(code) != fixed[identifier][code]:
                errors.append({'code': 'catalog_changed', 'field': name, 'id': identifier,
                               'message': '平台字段定义已变化，需核对更新固定目录。'})
    for identifier in args['dimension_ids']:
        parent = DIMENSIONS[identifier].get('parentDimensionId')
        if parent and parent not in args['dimension_ids']:
            errors.append({'code': 'parent_dimension_required', 'id': identifier, 'parent_id': parent,
                           'message': '该维度需要同时选择父维度，不自动改变统计粒度。'})
    return errors


def prepared(client, args):
    meta = metadata(client, args)
    errors = compatibility(args, meta)
    available_filters = []
    for row in meta['dimensionFilterList']:
        identifier = row['dimensionId']
        supported = identifier == 426 and row.get('fieldCode') == 'kdt_id'
        definition = {'dimension_id': identifier, 'name': row.get('fieldName', ''),
                      'field_code': row.get('fieldCode'), 'supported': supported}
        if supported and not errors:
            definition.update(operators=['EQUAL'], values=shops(client), value_type='string[]',
                              within_field='or', between_fields='and')
        else:
            definition['reason'] = ('组合无效，先修正维度和指标。' if errors else
                                    '平台允许该筛选，但当前抓包缺少其值选项和提交格式，需适配后才能执行。')
        available_filters.append(definition)
    selected_dimensions = [DIMENSIONS[i] for i in args['dimension_ids']]
    selected_metrics = [METRICS[i] for i in args['metric_ids']]
    output_fields = [
        {'kind': 'dimension', 'id': row['id'], 'name': row['fieldName'], 'code': row['fieldCode']}
        for row in selected_dimensions
    ] + [
        {'kind': 'metric', 'id': row['id'], 'name': row['indexChAlias'], 'code': row['indexName'],
         'format': row['formattedTemplate']}
        for row in selected_metrics
    ]
    result = {
        'status': 'invalid_conditions' if errors else 'prepared', 'valid': not errors,
        'catalog_version': snapshot()['catalog_version'],
        'selection': {k: copy.deepcopy(args[k]) for k in SELECTION},
        'aggregation': 'daily',
        'selected_dimensions': selected_dimensions,
        'selected_metrics': selected_metrics,
        'output_fields': output_fields,
        'compatible_dimension_ids': [row['id'] for row in meta['dimensionList'] if row['id'] in DIMENSIONS],
        'compatible_metric_ids': [row['id'] for row in meta['indexList'] if row['id'] in METRICS],
        'available_filters': available_filters, 'errors': errors,
        'execution': {'supported': ['preview', 'export'], 'full_export_supported': True,
                      'preview_limit': 10, 'aggregation': '自然日，每日分别汇总'},
        'next': '仅使用 supported=true 的筛选；preview 为最多10行预览；需要全量数据时 export，程序会重新校验并下载到本人缓存。',
    }
    return result, meta


def check_filters(args, result, meta):
    errors = list(result['errors'])
    available = {row['dimension_id']: row for row in result['available_filters']}
    definitions = {row['dimensionId']: row for row in meta['dimensionFilterList']}
    native = []
    for selected in args['filters']:
        identifier = selected['dimension_id']
        field = available.get(identifier)
        if field is None:
            errors.append({'code': 'filter_not_allowed', 'id': identifier,
                           'message': '该维度、指标组合不支持此筛选，未执行查询。'})
            continue
        if not field['supported'] or errors:
            errors.append({'code': 'filter_adapter_required', 'id': identifier,
                           'message': '该筛选的提交格式尚未适配，未执行查询。'})
            continue
        allowed = {row['value'] for row in field['values']}
        if not set(selected['values']).issubset(allowed):
            errors.append({'code': 'filter_value_denied', 'id': identifier,
                           'message': '筛选值不在当前账号、当前店铺返回的可用选项中，未执行查询。'})
            continue
        row = definitions[identifier]
        native.append({**row, 'fieldCnName': row['fieldName'], 'operator': 'EQUAL',
                       'shop': [int(v) for v in selected['values']], 'type': 'shop',
                       'filterValue': ','.join(selected['values']),
                       'data': {**row, 'reportTemplateId': 18}})
    return errors, native


def run(client, arguments, frame=None):
    args = normalize(arguments)
    if args['action'] == 'catalog':
        return {'code': 0, 'data': compact_catalog()}
    if args['action'] in ('resume', 'cleanup'):
        from .jobs import run_job
        return run_job(client, args, frame or {})
    result, meta = prepared(client, args)
    if args['action'] == 'prepare':
        return {'code': 0, 'data': client.redact(result)}
    errors, native_filters = check_filters(args, result, meta)
    result.update(valid=not errors, errors=errors, filters=args['filters'],
                  status='invalid_conditions' if errors else 'validated')
    if errors or args['action'] == 'validate':
        return {'code': 0, 'data': client.redact(result)}
    body = payload(args)
    body['dimensionFilterList'] = native_filters
    # These are the exact live compatible definitions used by the captured UI.
    body['reportConfig'] = meta
    if args['action'] == 'export':
        from .jobs import run_job
        return run_job(client, args, frame or {}, body)
    preview = client.api('preview', body=body)
    values = preview.get('dataValues') if isinstance(preview, dict) else None
    rows = values.get('data') if isinstance(values, dict) else None
    columns = preview.get('indexMetaResult') if isinstance(preview, dict) else None
    if (not isinstance(rows, list) or len(rows) > 10 or not isinstance(columns, dict)
            or any(not isinstance(row, dict) for row in rows)):
        raise ToolError('invalid_upstream_response', '自助取数预览结构异常，不能作为成功或零数据。', 1)
    return {'code': 0, 'data': client.redact({
        'status': 'previewed', 'valid': True, 'complete': False, 'coverage': 'preview_only',
        'selection': result['selection'], 'filters': args['filters'],
        'aggregation': 'daily', 'row_count': len(rows), 'preview_limit': 10,
        'columns': columns, 'rows': rows, 'current_range': values.get('currentRange'),
        'warnings': ['仅预览最多10行，不能当作全量报表或全店零数据；需要全量时调用 export。',
                     '按自然日和所选维度分别统计；不可将多日、多商品或多店访客数相加后称为统一去重人数。'],
    })}
