"""Pinned public field definitions; never persist HAR credentials or shop data."""
import copy
import json
from functools import lru_cache
from importlib.resources import files


@lru_cache(maxsize=1)
def _snapshot():
    return json.loads(files(__package__).joinpath('catalog.json').read_text(encoding='utf-8'))


def snapshot():
    return copy.deepcopy(_snapshot())


def definitions(kind):
    return {row['id']: row for row in snapshot()[kind]}


def compact_catalog():
    data = snapshot()
    return {
        'catalog_version': data['catalog_version'],
        'scope': '有赞门店/连锁，自然日统计报表；候选存在不代表组合兼容或当前店铺已开通。',
        'dimensions': [{'id': row['id'], 'name': row['fieldName'],
                        'group': row['dimClassName'],
                        **({'parent_id': row['parentDimensionId']} if row.get('parentDimensionId') else {})}
                       for row in data['dimensions']],
        'metrics': [{'id': row['id'], 'name': row['indexChAlias'],
                     'group': row['businessDomainName'], 'format': row['formattedTemplate']}
                    for row in data['metrics']],
        'next': '选定 dimension_ids、metric_ids、start_date、end_date 后调用 prepare；筛选条件以该次返回为准。',
    }
