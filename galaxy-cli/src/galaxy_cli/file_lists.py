"""Deterministic column extraction and owner-scoped JSON list references."""
import json
import math
import os
from decimal import Decimal
from jsonschema import Draft202012Validator
from .excel.schema import SOURCE, normalize as normalize_source
from .file_scope import relative_parts, source_file, regular_file, fingerprint
from .registry import ToolError
from .request_cache import CachedDataset

INPUT={'type':'object','additionalProperties':False,'required':['source','column'],'properties':{
    'source':SOURCE,'column':{'type':'string','minLength':1},'limit':{'type':'integer','minimum':1}}}
OUTPUT={'type':'object','required':['path','count','total_unique','rows','blank','duplicates','has_more','format','size','metadata_path']}


def normalize(value):
    if not isinstance(value,dict) or not Draft202012Validator(INPUT).is_valid(value):
        raise ToolError('invalid_input','需 source={path} 和 column 列名；可选 limit 为去重后需要的数量。')
    normalize_source({'source':value['source']},'inspect')
    return value


def text(value):
    if value is None:return ''
    if isinstance(value,float):
        if not math.isfinite(value):return ''
        if value.is_integer():return str(int(value))
    if isinstance(value,Decimal):return format(value,'f')
    return str(value).strip()


def extract(arguments, frame):
    from .excel.engine import read_table, require_columns
    normalize(arguments)
    try:df,meta=read_table(arguments['source'],frame)
    except ToolError:raise
    except Exception:
        raise ToolError('column_read_failed','源文件解析失败，请检查工作表、表头和编码。') from None
    column=arguments['column'];require_columns(df,[column])
    values=[];seen=set();empty=duplicates=0
    for raw in df[column]:
        value=text(raw)
        if not value:empty+=1;continue
        if value.startswith('='):
            raise ToolError('source_formula','目标列包含公式，请提供实际值；不会执行公式或猜测结果。')
        if value in seen:duplicates+=1;continue
        seen.add(value);values.append(value)
    selected=values[:arguments.get('limit',len(values))]
    query={'command':'file.column-list','column':column,'sheet':meta['sheet']}
    with CachedDataset(frame,'file/column-list',query,format='json') as dataset:
        dataset.append(json.dumps(selected,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()+b'\n')
        dataset.metadata.update(complete=True,count=len(selected),total=len(values),coverage='selected_unique_values')
        dataset.save();receipt=dict(dataset.metadata)
    return {'path':receipt['sandbox_path'],'metadata_path':receipt['metadata_path'],'format':'json','size':receipt['size'],
        'count':len(selected),'total_unique':len(values),'rows':len(df),'blank':empty,'duplicates':duplicates,
        'has_more':len(selected)<len(values)}


def read_list(path, frame):
    """Only a JSON string array inside the caller's server-selected directories."""
    directory=frame.get('workspace_directory')
    if path.startswith('/account-cache/'):
        directory=frame.get('cache_directory');path=path[len('/account-cache/'):]
    elif path.startswith('/account-files/'):path='library/'+path[len('/account-files/'):]
    elif path.startswith('/workspace/'):path=path[len('/workspace/'):]
    relative_parts(path)
    if not path.endswith('.json') or not isinstance(directory,str):
        raise ToolError('invalid_list','list_path 需指向本人目录中的 JSON 字符串数组，优先使用 file.column-list 返回的 path。')
    with source_file(directory,path) as fd:
        before=regular_file(fd)
        if before.st_size>frame.get('source_limit_bytes',512*1024*1024):
            raise ToolError('source_size','列表文件超过当前账号允许的大小。')
        try:
            with os.fdopen(os.dup(fd),'rb') as stream:value=json.load(stream)
        except (ValueError,UnicodeError):raise ToolError('invalid_list','列表文件不是有效 JSON。') from None
        if fingerprint(before)!=fingerprint(regular_file(fd)):
            raise ToolError('source_changed','读取时列表文件发生变化，请重试。')
    if not isinstance(value,list) or any(not isinstance(item,str) for item in value):
        raise ToolError('invalid_list','列表文件必须是 JSON 字符串数组，不能是表格对象或完整业务回执。')
    return value
