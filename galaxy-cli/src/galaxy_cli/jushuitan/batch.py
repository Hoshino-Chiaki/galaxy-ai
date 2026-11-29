"""All pages for exact online order IDs, streamed to an account cache."""
import hashlib
import json
from jsonschema import Draft202012Validator
from ..file_lists import read_list
from ..file_scope import relative_parts
from ..registry import ToolError
from ..request_cache import CachedDataset
from .orders import Client, TEXT, payload

INPUT={'type':'object','additionalProperties':False,'properties':{
    'online_order_nos':{'type':'array','minItems':1,'items':{'type':'string','maxLength':500}},
    'list_path':{'type':'string','minLength':1,'maxLength':2048},
    'batch_size':{'type':'integer','minimum':1,'maximum':5000},
    'page_size':{'type':'integer','minimum':1,'maximum':50}},
    'oneOf':[{'required':['online_order_nos'],'not':{'required':['list_path']}},
             {'required':['list_path'],'not':{'required':['online_order_nos']}}]}
OUTPUT={'type':'object','required':['path','sandbox_path','metadata_path','format','size','input_count','processed_inputs',
    'count','pages','batches','total_batches','complete','success','partial']}


def normalize(value):
    if not isinstance(value,dict) or not Draft202012Validator(INPUT).is_valid(value):
        raise ToolError('invalid_input','请提供 online_order_nos 数组或 list_path 列表文件，两者不能同时填写；batch_size 为1—5000，page_size 为1—50。')
    if 'list_path' in value:
        path=value['list_path']
        for prefix in ('/workspace/','/account-files/','/account-cache/'):
            if path.startswith(prefix):path=path[len(prefix):];break
        relative_parts(path)
    return value


def inputs(arguments,frame):
    values=read_list(arguments['list_path'],frame) if 'list_path' in arguments else arguments['online_order_nos']
    result=[];seen=set()
    for raw in values:
        value=raw.strip()
        if not value:continue
        if len(value)>500 or any(ord(c)<32 or ord(c)==127 for c in value):
            raise ToolError('invalid_input','线上订单号包含不允许的字符或长度过大。')
        if value not in seen:seen.add(value);result.append(value)
    return result


def collect(arguments,frame,*,client=None,cancel=None,progress=None,validate=None):
    normalize(arguments);values=inputs(arguments,frame)
    batch_size=arguments.get('batch_size',5000);page_size=arguments.get('page_size',50)
    batches=(len(values)+batch_size-1)//batch_size
    query={'command':'jushuitan.order-batch','input_count':len(values),'batch_size':batch_size,'page_size':page_size,
        'input_sha256':hashlib.sha256(json.dumps(values,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()}
    # Empty files produce a complete empty dataset, never an unfiltered query.
    client=client or (Client(frame.get('categories',{}).get('jushuitan',{})) if values else None)
    with CachedDataset(frame,'jushuitan/order-batch',query,cancel=cancel) as dataset:
        dataset.metadata.update(input_count=len(values),processed_inputs=0,batches=0,total_batches=batches,
            total=0,coverage='requested_online_order_nos',success=False,partial=False)

        def check():
            dataset.check_cancelled()
            if validate is not None:validate()

        def post(body):
            check();result=client.post(body);check();return result

        def record(kind,batch,data,page=None):
            row={'kind':kind,'batch':batch,'data':data}
            if page is not None:row['page']=page
            dataset.append(json.dumps(row,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()+b'\n')

        def count(body):
            value=post({**body,'searchType':2})
            if type(value.get('total')) is not int or value['total']<0:
                raise ToolError('jushuitan_invalid_response','聚水潭未返回有效总数，不能当作零订单。')
            return value

        try:
            for index,start in enumerate(range(0,len(values),batch_size),1):
                chunk=values[start:start+batch_size]
                base=payload({'online_order_nos':chunk,'page_size':page_size,'page':1})
                before=count(base);expected=before['total'];record('count',index,before)
                dataset.metadata['total']+=expected
                page=1;returned=0;seen=set()
                while returned<expected:
                    if progress:progress(batch=index,total_batches=batches,page=page,
                        total_pages=(expected+page_size-1)//page_size,rows=dataset.metadata['count'],unit='pages')
                    response=post({**base,'pageNum':page,'searchType':1});rows=response.get('data')
                    if not isinstance(rows,list) or len(rows)>page_size:
                        raise ToolError('jushuitan_invalid_response','聚水潭返回的分页结构无效，不能当作完整数据。')
                    if not rows:
                        raise ToolError('jushuitan_incomplete','提前遇到空页，已取得记录与总数不一致，部分数据已保留。')
                    digest=hashlib.sha256(json.dumps(rows,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
                    if digest in seen:
                        raise ToolError('jushuitan_pagination_repeated','聚水潭重复返回相同分页，已停止，不能当作完整数据。')
                    seen.add(digest);record('page',index,response,page)
                    returned+=len(rows);dataset.metadata['count']+=len(rows);dataset.metadata['pages']+=1
                    dataset.save()
                    if progress:progress(batch=index,total_batches=batches,page=page,
                        total_pages=(expected+page_size-1)//page_size,rows=dataset.metadata['count'],unit='pages')
                    if returned>expected or len(rows)<page_size and returned<expected:
                        raise ToolError('jushuitan_incomplete','分页记录数与计数不一致，部分数据已保留。')
                    page+=1
                after=count(base);record('count_after',index,after)
                if after['total']!=expected:
                    raise ToolError('jushuitan_count_changed','查询期间订单总数发生变化，已保存快照但不能视为完整结果。')
                dataset.metadata.update(batches=index,processed_inputs=start+len(chunk));dataset.save()
            dataset.metadata.update(complete=True,success=True)
        except ToolError as error:
            if error.code=='cache_cancelled':raise
            dataset.metadata.update(complete=False,success=False,partial=dataset.metadata['count']>0,
                error={'code':error.code,'message':error.message})
        dataset.save()
        result=dict(dataset.metadata)
    return {**result,'cached':True,'read_hint':
        'JSONL逐行读取；kind=page时data是完整上游分页，订单数组在data.data；count/count_after为计数响应。'
        '每批最多5000个输入订单号，工具已自动分批和翻页；不要再按页反复调用。'
        'complete/success须同时为true才表示本次指定范围已拉完；count是实际返回行数，不等于输入订单号数量；未查到的订单不等于失败。'}
