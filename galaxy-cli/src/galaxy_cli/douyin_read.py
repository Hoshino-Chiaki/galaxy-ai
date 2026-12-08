"""Additional fixed read APIs, kept separate from all transactional write APIs."""
import hashlib
import json
import time
from datetime import datetime,timedelta,timezone
from .registry import ToolError

TEXT_ID={'type':'string','minLength':1,'maxLength':128,'pattern':r'^[^\s,\x00-\x1f]+$'}
IDS=lambda maximum:{'type':'array','items':TEXT_ID,'minItems':1,'maxItems':maximum,'uniqueItems':True}
DAY={'type':'string','pattern':r'^\d{4}-\d{2}-\d{2}$'}
PATHS={
 'product-detail':'/goodlife/v1/goods/product/online/get/',
 'categories':'/goodlife/v1/goods/category/get/',
 'refunds':'/goodlife/v1/akte/after_sale/order/query/',
 'refund-detail':'/goodlife/v1/akte/after_sale/order_detail/get/',
 'verifications':'/goodlife/v1/fulfilment/certificate/verify_record/query/',
 'ledgers':'/goodlife/v1/settle/ledger/query_record_by_cert/',
 'bills':'/goodlife/v1/settle/bill/composite_query/',
 'withdrawals':'/goodlife/v1/settle/withdraw/composite_query/',
}
PERMISSIONS={'douyin.'+name:permission for name,permission in {
 'product-detail':'douyin:product:detail:read','categories':'douyin:category:read',
 'refunds':'douyin:refund:read','refund-detail':'douyin:refund:detail:read',
 'verifications':'douyin:verification:read','ledgers':'douyin:ledger:read',
 'bills':'douyin:bill:read','withdrawals':'douyin:withdrawal:read'}.items()}


def schemas(common,date,schema):
    return {
     'product-detail':schema({**common,'product_ids':IDS(10),'out_ids':IDS(10)}),
     'categories':schema({**common,'category_id':TEXT_ID,'query_category_type':{'type':'integer','enum':[0,1]}}),
     'refunds':schema({**common,'start_time':date,'end_time':date,'time_type':{'type':'string','enum':['create','done']},
                       'refund_status':{'type':'integer','enum':[9,10,20,25,30,40,50,59]}},['start_time','end_time']),
     'refund-detail':schema({**common,'order_id':TEXT_ID,'certificate_id':TEXT_ID},['order_id']),
     'verifications':schema({**common,'start_time':date,'end_time':date,'poi_ids':IDS(50)},['start_time','end_time']),
     'ledgers':schema({**common,'certificate_ids':IDS(20)},['certificate_ids']),
     'bills':schema({**common,'bill_date':DAY,'include_sub_accounts':{'type':'boolean'},
                    'biz_type':{'type':'integer','enum':[1,3,5]},'withdraw_id':TEXT_ID},['bill_date']),
     'withdrawals':schema({**common,'start_date':DAY,'end_date':DAY},['start_date','end_date']),
    }


def normalize(name,body):
    if name=='product-detail' and (('product_ids' in body)==('out_ids' in body)):
        raise ToolError('invalid_input','商品详情须提供 product_ids 或 out_ids 二选一，最多10个；来客创建商品使用 product_ids。')
    if name in ('refunds','verifications'):
        try:
            a,b=(datetime.strptime(body[k],'%Y-%m-%d %H:%M:%S') for k in ('start_time','end_time'))
            if not timedelta(0)<=b-a<=timedelta(days=31):raise ValueError()
        except ValueError:raise ToolError('invalid_input','日期须有效且单次跨度不超过31天；均按北京时间。') from None
    if name in ('bills','withdrawals'):
        try:
            if name=='bills':datetime.strptime(body['bill_date'],'%Y-%m-%d')
            else:
                a,b=(datetime.strptime(body[k],'%Y-%m-%d') for k in ('start_date','end_date'))
                if not timedelta(0)<=b-a<=timedelta(days=30):raise ValueError()
        except ValueError:raise ToolError('invalid_input','账单日期无效，提现一次最多31个自然日。') from None
    if name=='refunds':body.setdefault('time_type','create')
    if name=='categories':body.setdefault('query_category_type',0)
    if name=='bills':body.setdefault('include_sub_accounts',False);body.setdefault('biz_type',1)
    return body


PREFIX='公司共享抖音账号池的只读工具；受本工具独立权限控制，结果保存调用人自己的 /account-cache。先用douyin.status确认connection_id及account_id；仅一个选项可自动选，多选项须沿用已确认范围或询问。不可传密钥或任意URL，不执行退款、核销或商品修改。'
DESCRIPTIONS={
 'product-detail':PREFIX+' 批量查询商品线上详情（最多10个）：product_ids或out_ids二选一；来客商品用product_ids。保留SKU、价格、套餐、可用门店等官方原字段；部分身份可能脱敏或查不到其他服务商商品，缺失不能补0。',
 'categories':PREFIX+' 查询商品类目：category_id默认0根级，query_category_type=0直接子级/1子树。只读商户可发布分类，不推断不存在的类目。',
 'refunds':PREFIX+' 退款单列表，start_time/end_time北京时间YYYY-MM-DD HH:mm:ss，最多31天，time_type=create退款创建时间或done退款完成时间；refund_status可选9初始化/10审核中/20已审核/25拒绝/30仲裁/40取消/50成功/59失败。自动游标分页。仅指定商户自身，不保证包含子商户；不把退款申请当实际退款。',
 'refund-detail':PREFIX+' 根据真实order_id及可选certificate_id查询售后/退款明细，保留原退款状态、金额、券关系。此工具不发起退款、不审核退款。结果若has_more=true标注未完整。',
 'verifications':PREFIX+' 查询验券/撤销历史，start_time/end_time北京时间，最多31天；可选poi_ids门店ID数组。程序按20条自动游标分页；保留撤销、重复核销记录，不把核销流水直接等同销售收入。',
 'ledgers':PREFIX+' 按certificate_ids券ID数组查分账明细，一次最多20个（本工具限制）。先用verifications取得真实certificate_id。核销约1小时后才有分账；预计分账不是已到账。通兑券同券可能两笔，不按verify_id简单去重；金额单位和正负依官方字段，不能猜测。',
 'bills':PREFIX+' 到综行业综合账单明细。bill_date必填YYYY-MM-DD结算日期；include_sub_accounts=false仅所选账户，true通过root_account_id查询根账户及门店账户；biz_type默认1团购，可选3买单/5点单。自动50条游标分页。官方金额可能为绝对值，须按结算/业务类型区分核销与撤销，禁止把所有金额直接相加称净收入。',
 'withdrawals':PREFIX+' 到综行业提现记录（只查，不发起提现）。start_date/end_date必填YYYY-MM-DD，最多31个自然日；仅指定商户自身，不表示全连锁门店。自动50条游标分页；同一天可多笔，提现时间口径不同于成交/核销时间。',
}


def pages(name,body,account_id,request,*,cancel=None,deadline=None):
    query={'account_id':account_id}
    key=None;size=0
    if name=='product-detail':
        field='product_ids' if 'product_ids' in body else 'out_ids';query[field]=','.join(body[field]);key='product_onlines'
    elif name=='categories':
        query.update(category_id=body.get('category_id','0'),query_category_type=body['query_category_type'])
    elif name=='refund-detail':
        query['order_id']=body['order_id'];key='after_sale_order_list'
        if 'certificate_id' in body:query['certificate_id']=body['certificate_id']
    elif name=='ledgers':query['certificate_ids']=','.join(body['certificate_ids']);query.pop('account_id');key='records'
    elif name in ('refunds','verifications'):
        for field in ('start_time','end_time'):
            value=int(datetime.strptime(body[field],'%Y-%m-%d %H:%M:%S').replace(tzinfo=timezone(timedelta(hours=8))).timestamp())
            target=(('create_order_' if body['time_type']=='create' else 'refund_done_')+field) if name=='refunds' else field
            query[target]=value
        query['cursor']='0'
        if name=='refunds':
            key='after_sale_order_list';size=100;query['page_size']=size
            if 'refund_status' in body:query['refund_status']=body['refund_status']
        else:
            key='records';size=20;query['size']=size
            if 'poi_ids' in body:query['poi_ids']=','.join(body['poi_ids'])
    elif name=='bills':
        key='ledger_records';size=50;query.update(bill_date=body['bill_date'],size=size,cursor='0',biz_type=body['biz_type'])
        if body['include_sub_accounts']:query['root_account_id']=account_id
        if 'withdraw_id' in body:query['withdraw_id']=body['withdraw_id']
    else:
        key='bill_withdraw_records';size=50;query.update(start_date=body['start_date'],end_date=body['end_date'],size=size,cursor='0')
    count=0;seen=set();hashes=set()
    for page in range(1,501):
        if cancel and cancel.is_set():raise ToolError('interrupted','抖音查询已停止，缓存不完整。',1)
        if deadline and time.monotonic()>deadline:raise ToolError('douyin_timeout','抖音查询超时，请缩小日期范围。',1)
        data=request(PATHS[name],query)
        rows=[data] if key is None else data.get(key)
        if not isinstance(rows,list) or any(not isinstance(r,dict) for r in rows):raise ToolError('douyin_invalid_response','抖音缺少预期明细数组，不能当作零条。',1)
        digest=hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
        if rows and digest in hashes:raise ToolError('douyin_pagination_stalled','抖音重复返回同一页，查询未完整。',1)
        hashes.add(digest);count+=len(rows)
        if size:
            more=data.get('has_more')
            if name=='verifications':
                if more is not None and type(more) is not bool:raise ToolError('douyin_invalid_response','验券分页标记无效。',1)
                more=(len(rows)==size) if more is None else more
                cursor=data.get('cursor') or (rows[-1].get('cursor') if rows else None)
            else:
                if type(more) is not bool:raise ToolError('douyin_invalid_response','抖音缺少明确分页标记。',1)
                cursor=data.get('cursor')
            if more and (not rows or not cursor or str(cursor) in seen):raise ToolError('douyin_pagination_stalled','抖音分页游标没有推进，查询未完整。',1)
        else:more=data.get('has_more',False);cursor=None
        reason='single_page_requested' if more and not body.get('all_pages',True) else 'upstream_detail_truncated' if more and not size else 'page_safety_limit' if more and page==500 else None
        yield rows,{'count':count,'pages':page,'complete':not more,'total':None,'incomplete_reason':reason,
                    'coverage':'selected_account_and_sub_accounts' if name=='bills' and body['include_sub_accounts'] else 'selected_account'}
        if not more or reason:return
        seen.add(str(cursor));query['cursor']=str(cursor)
        if cancel:cancel.wait(.12)
        else:time.sleep(.12)
