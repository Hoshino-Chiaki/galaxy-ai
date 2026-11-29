"""Current-shop official export columns; business requirements choose the subset."""
from ..registry import ToolError


def normalize_export_options(value):
    if not isinstance(value, dict) or not isinstance(value.get('categoryMapping'), dict) or not isinstance(value.get('fieldInfo'), dict):
        raise ToolError('invalid_export_fields', '有赞导出字段配置格式异常。', 1)
    categories, codes, required = [], [], []
    for key, rows in value['fieldInfo'].items():
        if key not in value['categoryMapping'] or not isinstance(rows, list):
            raise ToolError('invalid_export_fields', '有赞导出字段分类不完整。', 1)
        fields = []
        for row in rows:
            if (not isinstance(row, dict) or not isinstance(row.get('code'), str) or not row['code']
                    or not isinstance(row.get('desc'), str) or not row['desc']
                    or row.get('categoryCode') != key or row['code'] in codes
                    or 'mustChoose' in row and type(row['mustChoose']) is not bool):
                raise ToolError('invalid_export_fields', '有赞导出字段标识缺失、重复或分类不一致。', 1)
            codes.append(row['code'])
            mandatory = row.get('mustChoose', False)
            if mandatory:
                required.append(row['code'])
            fields.append({'code': row['code'], 'name': row['desc'], 'required': mandatory,
                           'expands_to_multiple_columns': row['code'] == '#_RELATION'})
        categories.append({'code': key, 'name': value['categoryMapping'][key], 'fields': fields})
    if not codes:
        raise ToolError('invalid_export_fields', '有赞未返回可用导出字段。', 1)
    selection = {'type': 'array', 'uniqueItems': True, 'items': {'enum': codes}}
    if required:
        selection['allOf'] = [{'contains': {'const': code}} for code in required]
    return {'status': 'ready', 'total': len(codes), 'required_codes': required, 'categories': categories,
            'selection_schema': selection,
            'selection_rule': 'AI 根据分析任务选择需要的字段 code，不默认全选或沿用上次全选；程序始终补齐平台必选字段。'}


def choose_export_columns(options, selected):
    known = {f['code'] for category in options['categories'] for f in category['fields']}
    if (not isinstance(selected, list) or any(not isinstance(code, str) or code not in known for code in selected)
            or len(set(selected)) != len(selected)):
        invalid = [code for code in selected if isinstance(code, str) and code not in known] if isinstance(selected, list) else []
        detail = '不存在的字段 code：' + '、'.join(code[:80] for code in invalid[:10]) + '。' if invalid else ''
        if isinstance(selected, list) and all(isinstance(code, str) for code in selected) and len(set(selected)) != len(selected):
            detail += '字段 code 重复。'
        raise ToolError('invalid_export_columns', detail + '导出列必须是不重复的当前店铺字段 code，请按 prepare.export_fields 选择，不猜测值。')
    return list(dict.fromkeys([*options['required_codes'], *selected]))
