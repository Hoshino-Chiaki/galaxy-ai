"""Fixed SELECTs for product discovery and product-by-branch stock snapshots."""
import hashlib
import json
import time
from decimal import Decimal

from .inventory_cost import SqlClient as BaseClient, number, text_code
from .stock_schema import normalize, ID, TEXT
from ..registry import ToolError
from ..request_cache import CachedDataset

BATCH_SIZE=200
MAX_MATRIX=200000
PRODUCT_FIELDS='p.TypeID AS product_id,p.BarCode AS barcode,p.UserCode AS goods_code,p.FullName AS product_name,p.Standard AS specification,p.Type AS model,p.Unit1 AS unit,p.Stop AS stopped'

def inside(identifier,roots):
    return roots is None or any(identifier.startswith(root) for root in roots)

def literal_like(word):
    return '%'+word.replace('~','~~').replace('%','~%').replace('_','~_').replace('[','~[')+'%'

class SqlClient(BaseClient):
    def fetch(self,sql,params=()):
        try:
            with self.connection.cursor() as cursor:
                cursor.execute(sql,tuple(params));return cursor.fetchall()
        except self.driver.Error:
            raise ToolError('gjp_stock_query_failed','库存数据库查询失败或超时；请检查summary.complete，部分缓存不能作为完整结果。') from None

    def organizations(self,roots):
        where='b.Deleted=0'
        params=[]
        if roots is not None:
            where+=' AND ('+' OR '.join('LEFT(b.BranchID,LEN(%s))=%s' for _ in roots)+')'
            params=[v for root in roots for v in (root,root)]
        return self.fetch(f'''SELECT b.BranchID AS organization_id,b.FullName AS organization_name,
            b.ParID AS parent_id,b.Sonnum AS child_count,COUNT(s.TypeID) AS warehouse_count
            FROM dbo.Branch b LEFT JOIN dbo.Stock s ON s.BranchID=b.BranchID AND s.Deleted=0 AND s.SonNum=0
            WHERE {where} GROUP BY b.BranchID,b.FullName,b.ParID,b.Sonnum ORDER BY b.BranchID''',params)

    def search(self,term,limit):
        words=term.split()
        if not words or len(words)>8:
            raise ToolError('invalid_input','每组搜索词不能为空，最多8个空格分隔的关键词。')
        predicates=' AND '.join("CONCAT(p.FullName,' ',p.Standard,' ',p.Type,' ',p.BarCode,' ',p.UserCode) LIKE %s ESCAPE '~'" for _ in words)
        # limit is validated by the schema, not an arbitrary SQL fragment.
        return self.fetch(f'''SELECT TOP ({limit+1}) {PRODUCT_FIELDS} FROM dbo.Ptype p
            WHERE p.Deleted=0 AND p.SonNum=0 AND {predicates} ORDER BY p.TypeID''',[literal_like(w) for w in words])

    def products(self,values,by_barcode):
        column='BarCode' if by_barcode else 'TypeID'
        return self.fetch(f'''SELECT {PRODUCT_FIELDS} FROM dbo.Ptype p WHERE p.Deleted=0 AND p.SonNum=0
            AND p.{column} IN ({','.join('%s' for _ in values)}) ORDER BY p.TypeID''',values)

    def stocks(self,products,organizations):
        ids=[p['product_id'] for p in products]
        orgs=[o['organization_id'] for o in organizations]
        if not ids or not orgs:return []
        return self.fetch(f'''SELECT g.PtypeId AS product_id,s.BranchID AS organization_id,
            COUNT_BIG(*) AS inventory_rows,SUM(CAST(g.Qty AS decimal(28,8))) AS quantity
            FROM dbo.GoodsStocks g JOIN dbo.Stock s ON s.TypeID=g.KtypeId AND s.Deleted=0 AND s.SonNum=0
            WHERE g.PtypeId IN ({','.join('%s' for _ in ids)}) AND s.BranchID IN ({','.join('%s' for _ in orgs)})
            GROUP BY g.PtypeId,s.BranchID''',ids+orgs)

def inputs(arguments,frame):
    if 'source' in arguments:
        from ..excel.engine import read_table,require_columns
        from jsonschema import Draft202012Validator
        df,_=read_table(arguments['source'],frame)
        by_barcode='barcode_column' in arguments
        column=arguments.get('barcode_column') or arguments['product_id_column']
        require_columns(df,[column])
        values=[text_code(v) for v in df[column] if v is not None and str(v).strip()]
        schema=TEXT if by_barcode else ID
        if any(not Draft202012Validator(schema).is_valid(v) for v in values):
            raise ToolError('invalid_input','文件中的商品ID或条码无效，请保留文本及前导零。')
    else:
        by_barcode='barcodes' in arguments
        values=arguments.get('barcodes',arguments.get('product_ids',[]))
    values=list(dict.fromkeys(values))
    if not values or len(values)>5000:
        raise ToolError('invalid_input','每次批量查询须有1至5000个有效商品ID或条码。')
    return values,by_barcode

def select_organizations(available,requested,descendants,roots):
    if any(not inside(identifier,roots) for identifier in requested):
        raise ToolError('organization_forbidden','请求机构超出当前账号授权范围，不会扩大到其他门店。')
    index={o['organization_id']:o for o in available}
    if any(identifier not in index for identifier in requested):
        raise ToolError('organization_not_found','机构不存在、已删除或不可见；请重新读取organizations返回的真实ID。')
    selected=[o for o in available if any(o['organization_id']==r or descendants and o['organization_id'].startswith(r) for r in requested)]
    return [o for o in selected if o['warehouse_count']>0],[o['organization_id'] for o in selected if o['warehouse_count']==0]

def run(arguments,frame,client_factory=SqlClient):
    arguments=normalize(arguments)
    credentials=frame.get('categories',{}).get('gjp',{})
    identity=frame.get('cache_identity',{})
    if (credentials.get('mode')!='inventory-cost-database' or credentials.get('workspace_id')!=identity.get('workspace_id')
            or not identity.get('user_id') or 'stock_scope' not in credentials):
        raise ToolError('server_context_required','库存工具需要当前账号的服务端账套绑定和机构授权，不接受客户端数据库配置。')
    roots=credentials['stock_scope']
    if roots is not None and (not isinstance(roots,list) or not roots or any(not isinstance(x,str) or not x.isdigit() for x in roots)):
        raise ToolError('organization_forbidden','当前账号未配置有效的库存机构范围。')
    action=arguments['action'];values=[];by_barcode=False
    if action=='query':values,by_barcode=inputs(arguments,frame)
    query={'tool':'gjp.stock-batch','action':action,'database':credentials['database'],
           'source_revision':credentials['source_revision'],'input_sha256':hashlib.sha256(json.dumps([arguments,values],sort_keys=True).encode()).hexdigest()}
    summary={'action':action,'complete':False,'rows':0,'batches':0,'as_of':time.time(),'stock_basis':'current_book_quantity_base_unit'}
    preview=[];error=None;missing=[];omitted=[];seen_products=set();truncated=[]
    with CachedDataset(frame,'gjp/stock-batch',query,quota=frame.get('source_limit_bytes',512*1024*1024)) as dataset:
        def append(row):
            dataset.append((json.dumps(row,ensure_ascii=False,allow_nan=False)+'\n').encode())
            summary['rows']+=1
            if len(preview)<8:preview.append(row)
        try:
            with client_factory(credentials) as client:
                if action=='organizations':
                    for row in client.organizations(roots):append(row)
                    summary['batches']=1
                elif action=='search':
                    limit=arguments.get('limit_per_term',30)
                    for term in dict.fromkeys(arguments['terms']):
                        found=client.search(term,limit);cut=len(found)>limit
                        if cut:truncated.append(term)
                        append({'term':term,'candidates':found[:limit],'candidate_count':min(len(found),limit),
                                'truncated':cut,'match_status':'candidates' if found else 'not_found'})
                        summary['batches']+=1
                    summary.update(truncated_terms=truncated,candidates_complete=not truncated)
                else:
                    selected,omitted=select_organizations(client.organizations(roots),arguments['organization_ids'],arguments.get('include_descendants',True),roots)
                    if len(selected)>200 or len(selected)*len(values)>MAX_MATRIX:
                        raise ToolError('stock_scope_limit','所选范围超过20万商品×机构组合或200个机构，请缩小范围；不要逐门店并发请求。')
                    summary.update(organization_count=len(selected),requested_values=len(values),include_zero=arguments.get('include_zero',False),processed_values=0,matched_products=0,stock_rows=0)
                    for offset in range(0,len(values),BATCH_SIZE):
                        batch=values[offset:offset+BATCH_SIZE];products=client.products(batch,by_barcode)
                        found={p['barcode'] if by_barcode else p['product_id'] for p in products}
                        absent=[v for v in batch if v not in found];missing.extend(absent)
                        for value in absent:append({'record_type':'missing_product','requested_value':value,'selector':'barcode' if by_barcode else 'product_id','status':'not_found'})
                        # Distinct product IDs preserve duplicate barcodes as distinct candidates.
                        products=[p for p in products if p['product_id'] not in seen_products]
                        seen_products.update(p['product_id'] for p in products)
                        if len(seen_products)*len(selected)>MAX_MATRIX:
                            raise ToolError('stock_scope_limit','重复条码展开后的商品范围超过20万组合，请按商品ID缩小。')
                        stock={(str(r['product_id']),str(r['organization_id'])):r for r in client.stocks(products,selected)}
                        for product in products:
                            for org in selected:
                                raw=stock.get((product['product_id'],org['organization_id']))
                                qty=number(raw.get('quantity')) if raw else None
                                if not arguments.get('include_zero',False) and (qty is None or qty==0):continue
                                append({'record_type':'stock',**product,'organization_id':org['organization_id'],'organization_name':org['organization_name'],
                                        'warehouse_count':org['warehouse_count'],'quantity':None if qty is None else format(qty,'f'),
                                        'inventory_rows':raw['inventory_rows'] if raw else 0,
                                        'availability':('unknown_quantity' if raw else 'no_record') if qty is None else 'positive' if qty>0 else 'negative' if qty<0 else 'zero'})
                                summary['stock_rows']+=1
                        summary.update(processed_values=min(offset+BATCH_SIZE,len(values)),matched_products=len(seen_products))
                        summary['batches']+=1
                        dataset.metadata.update(count=summary['rows'],pages=summary['batches']);dataset.save()
            summary['complete']=True
        except ToolError as exc:
            error={'code':exc.code,'message':exc.message}
        summary.update(missing_product_count=len(missing),missing_products=missing[:20],
                       missing_products_truncated=len(missing)>20,organizations_without_warehouses=omitted[:20],
                       organizations_without_warehouses_count=len(omitted))
        dataset.metadata.update(count=summary['rows'],pages=summary['batches'],complete=summary['complete'],
                                coverage='requested_inventory_scope',business_success=error is None)
        dataset.save();receipt=dict(dataset.metadata)
    return {'data':{'summary':summary,'file':receipt,'preview':preview,**({'error':error} if error else {})}}
