"""Native exports with explicitly selected finance or built-in system templates."""
import asyncio
import csv
import datetime as dt
import hashlib
import io
import json
import re
import time
import uuid
from contextlib import nullcontext
from pathlib import Path
from urllib.parse import urlsplit,parse_qs,urljoin,urlencode

import httpx

from galaxy_cli.file_scope import source_file,root_directory,child_directory
from galaxy_cli.request_cache import CachedDataset
from galaxy_cli.tools.youzan.order_export import FINANCE_ORDER_COLUMNS, TEMPLATES
from ..account_storage import Accounts,atomic_json
from ..auth import AuthFailure
from .csrf import extract_csrf
from .http import read_youzan_page
from .service import owner_key
from .order_sms import OrderSms

TEMPLATE='AI财务订单表1'
SYSTEM_TEMPLATE='系统标准模板'
HEADERS=list(FINANCE_ORDER_COLUMNS)
FIELDS=['OrderID','GoodsTitle','SimpleOrderState','MainOrderState','BuyWay','OrderType']
SYSTEM_REQUIRED={'OrderID':'订单号','MainOrderState':'订单状态','BelongedShopName':'归属店铺',
    'BookTime':'订单创建时间','PayTime':'买家付款时间','SuccessTime':'交易成功时间',
    'GoodsTitle':'商品名称','GoodsSkuCode':'规格编码','GoodsKind':'商品一级分类',
    'GoodsKindSecond':'商品二级分类','GoodsKindThird':'商品三级分类','GoodsKindFourth':'商品四级分类',
    'GoodsTotalNum':'商品数量','GoodsActualDealPay':'商品实际成交金额',
    'GoodsRefundState':'商品退款状态','GoodsRefundFee':'商品已退款金额'}
CAR='https://carmen.youzan.com'
ACCOUNT='https://account.youzan.com'


class OrderExports:
    def __init__(self,youzan,files,verifications,*,transport=None,sleep=asyncio.sleep,sms_sender=None):
        self.youzan,self.files,self.verifications=youzan,files,verifications
        self.transport,self.sleep=transport,sleep
        self.sms_sender=sms_sender or OrderSms()
        self.locks={}

    def folder(self,user):
        return Accounts(self.youzan.directory).path(user,'tasks/youzan-order-export')

    def save(self,user,job):atomic_json(self.folder(user)/(job['job_id']+'.json'),job)

    def load(self,user,identifier):
        with source_file(self.folder(user),identifier+'.json') as fd:
            import os
            with os.fdopen(os.dup(fd),'r') as stream:job=json.load(stream)
        if job.get('user_id')!=user['id'] or job.get('workspace_id')!=user['workspace_id']:
            raise AuthFailure('export_not_found','导出任务不属于当前账号。',404)
        return job

    @staticmethod
    def stamp(credentials):
        return hashlib.sha256(json.dumps(credentials,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

    def validate(self,user,job,check):
        check()
        current=self.youzan.tool_credentials(user,job['shop_id'])
        if self.stamp(current)!=job['session_stamp']:
            raise AuthFailure('connection_changed','有赞会话已切换或刷新，请用新的会话续接导出。',409)

    def client(self,credentials):
        cookies=httpx.Cookies()
        for key,value in {**credentials.get('cookies',{}),'sid':credentials['sid'],'kdt_id':credentials['kdt_id']}.items():
            cookies.set(key,value,domain='.youzan.com',path='/')
        return httpx.AsyncClient(cookies=cookies,transport=self.transport,trust_env=False,follow_redirects=False,
            timeout=httpx.Timeout(30,connect=10),headers={'User-Agent':'Mozilla/5.0','Origin':'https://store.youzan.com',
                'Referer':'https://store.youzan.com/v2/order/exportList','Accept':'application/json'})

    def common(self,credentials):
        return {'source':'WEB_BACK_END','retail_source':'WEB-RETAIL-AJAX','idempotent_no':uuid.uuid4().hex,
                **{k:v for k,v in credentials.get('cookies',{}).items() if k in ('carmen_csrf_token','bifrost_csrf_token')}}

    async def request(self,client,method,url,*,params=None,data=None):
        try:
            response=await client.request(method,url,params=params,data=data)
            if response.status_code!=200:raise ValueError()
            result=response.json()
            if not isinstance(result,dict):raise ValueError()
            if 'response' in result:return result['response']
            if result.get('code') not in (0,200) or result.get('success') is False:
                message=str(result.get('msg',result.get('message','')))
                if re.search(r'ticket.*(?:不能为空|缺少|missing|required)',message,re.I):
                    raise AuthFailure('youzan_ticket_required','短信发送请求缺少本次行为验证ticket；不能据此判断账号风控。',409)
                if re.search(r'滑块|人机|安全验证|行为验证|图形|验证票据',message,re.I):
                    raise AuthFailure('youzan_security_required','有赞要求先人工完成安全验证，短信尚未确认发送。',409)
                raise AuthFailure('youzan_export_rejected','有赞未接受导出或验证请求，请检查会话和导出权限。',409)
            return result.get('data')
        except (httpx.HTTPError,ValueError):
            raise AuthFailure('youzan_export_unavailable','有赞导出接口暂不可用；已创建任务可用 job_id 续接。',502) from None

    async def template(self,client,credentials,name=TEMPLATE):
        if name not in TEMPLATES:raise AuthFailure('export_template_invalid','请选择AI财务订单表1或系统标准模板。',422)
        common={**self.common(credentials),'access_token':credentials['cookies'].get('access_token','')}
        found=[];page=1
        while True:
            result=await self.request(client,'GET','https://gateway.youzan.com/api/youzan.retail.export.list.customized/1.0.0',
                params={**common,'page_no':page,'page_size':20,'contain_system_template':'true'})
            items=result.get('items') if isinstance(result,dict) else None
            if not isinstance(items,list):raise AuthFailure('export_template_invalid','模板列表结构异常。',502)
            found.extend(row for row in items if isinstance(row,dict) and row.get('customer_template_name')==name)
            total=result.get('paginator',{}).get('total_count')
            if not items or isinstance(total,int) and page*20>=total:break
            page+=1
        if len(found)!=1:raise AuthFailure('export_template_missing',f'当前店铺未找到唯一的“{name}”模板，请核对可用模板。',409)
        identifier=found[0].get('customer_template_id')
        if (not isinstance(identifier,(str,int)) or isinstance(identifier,bool)
                or (str(identifier)!='system' if name==SYSTEM_TEMPLATE else not str(identifier).isdigit())):
            raise AuthFailure('export_template_invalid','所选模板身份无效，不替换为其他模板。',502)
        identifier=str(identifier)
        result=await self.request(client,'GET','https://gateway.youzan.com/api/youzan.retail.export.query.customized/1.0.0',
            params={**common,'customer_template_id':identifier})
        fields=result.get('required_order_fields') if isinstance(result,dict) else None
        if (not isinstance(fields,list) or not fields or any(not isinstance(row,dict)
                or not isinstance(row.get('name'),str) or not row['name']
                or not isinstance(row.get('title'),str) or not row['title'] for row in fields)):
            raise AuthFailure('export_template_invalid','模板字段定义异常，未创建导出。',502)
        names=[row['name'] for row in fields];headers=[row['title'] for row in fields]
        valid=(result.get('format')=='csv' and not result.get('disabled') and len(set(names))==len(names)
            and result.get('customer_template_name',name)==name
            and str(result.get('customer_template_id',identifier))==identifier)
        if name==TEMPLATE:
            valid=valid and result.get('dimension')=='goods' and names==FIELDS and headers==HEADERS
        else:
            # The official built-in definition omits dimension; item fields establish its grain.
            mapping=dict(zip(names,headers))
            valid=valid and result.get('dimension') in (None,'goods') and all(mapping.get(k)==v for k,v in SYSTEM_REQUIRED.items())
        if not valid:
            raise AuthFailure('export_template_changed',f'“{name}”的CSV维度或字段定义不符合要求，请核对模板。',409)
        return {'id':identifier,'headers':headers}

    async def export_csrf(self,client,credentials):
        saved=credentials.get('cookies',{})
        if saved.get('bifrost_csrf_token') or saved.get('carmen_csrf_token'):
            return saved.get('bifrost_csrf_token') or saved['carmen_csrf_token']
        # Standard shop entry prepares only this adapter's private cookie jar.
        # It never changes saved credentials or invokes the account login flow.
        url='https://www.youzan.com/v4/shop/enter-shop?'+urlencode({'kdtId':credentials['kdt_id'],
            'redirect':'https://store.youzan.com/v2/order/exportList'})
        allowed={('www.youzan.com','/v4/shop/enter-shop'),('store.youzan.com','/v2/order/exportList')}
        try:
            for _ in range(8):
                parts=urlsplit(url)
                if (parts.scheme!='https' or parts.port not in (None,443) or parts.username or parts.password
                        or (parts.hostname,parts.path) not in allowed):break
                status,headers,text=await read_youzan_page(client,url,headers={'Accept':'text/html'})
                if status in (301,302,303,307,308) and headers.get('location'):
                    url=urljoin(url,headers['location']);continue
                if status==200 and parts.hostname=='store.youzan.com':return extract_csrf(text)
                break
        except httpx.HTTPError:pass
        raise AuthFailure('verification_session_required','无法用现有会话准备订单导出验证，请检查该店铺会话及导出权限。',409)

    def mark_verification_pending(self,user,job,status):
        # Preserve the original task when the SDK cannot complete a challenge.
        job.update(status=status,needs_processing=True)
        self.save(user,job)
        return {'status':status,'job_id':job['job_id'],'template':job.get('template',TEMPLATE),'sms_sent':False,'needs_processing':True,
            'error':{'code':'youzan_'+status,'message':
                '有赞出现滑块验证，已标记待处理；未发送短信，原导出任务已保留。' if status=='slider_required' else
                '有赞出现额外行为验证，已标记待处理；未发送短信，原导出任务已保留。'}}

    async def run(self,user,context,body,credentials,check,*,interactive):
        async with self.locks.setdefault((user['id'],body.get('job_id','create')),asyncio.Lock()):
            if body['action']=='resume':
                job=self.load(user,body['job_id'])
                if job['shop_id']!=credentials['kdt_id']:raise AuthFailure('shop_scope_denied','请使用原导出任务对应的店铺续接。',409)
                job['session_stamp']=self.stamp(credentials)
                if job.get('receipt'):
                    for cached in job['receipt'].get('files') or [job['receipt']]:
                        with source_file(self.files.cache(user),cached['path']):pass
                    return job['receipt']
                pending=self.verifications.entries.get(job.get('challenge_id'))
                if pending is not None and pending.state in ('sent','received','checking') and self.verifications.monotonic()<pending.deadline:
                    if pending.owner!=(context.workspace_id,context.user_id,context.conversation_id):
                        raise AuthFailure('verification_busy','原导出任务在另一对话等待验证，请先完成或取消。',409)
                    self.verifications.get(context,pending.id)
                    return {**self.verifications.required(pending),'job_id':job['job_id'],'template':job.get('template',TEMPLATE)}
            else:
                job={'job_id':uuid.uuid4().hex,'user_id':user['id'],'workspace_id':user['workspace_id'],
                     'shop_id':credentials['kdt_id'],'session_stamp':self.stamp(credentials),
                     'start_time':body['start_time'],'end_time':body['end_time'],'template':body.get('template',TEMPLATE),
                     'status':'creating','created_at':int(time.time())}
            async with self.client(credentials) as client:
                self.validate(user,job,check)
                if 'upstream_id' not in job:
                    template=await self.template(client,credentials,job.get('template',TEMPLATE))
                    job['headers']=template['headers']
                    tz=dt.timezone(dt.timedelta(hours=8))
                    times={key:int(dt.datetime.strptime(job[key],'%Y-%m-%d %H:%M:%S').replace(tzinfo=tz).timestamp()*1000) for key in ('start_time','end_time')}
                    result=await self.request(client,'POST',CAR+'/gw/web/youzan.retail.trademanager.order.list/1.0.0/export',
                        data={**self.common(credentials),**times,'time_type':'book_time','search_label':'order_nos','order_sources':'[]',
                              'sort':0,'table_id_name':'全部','customer_template_id':template['id']})
                    if not str(result).isdigit():raise AuthFailure('export_create_failed','有赞未返回有效的导出任务ID。',502)
                    job.update(upstream_id=str(result),template_id=template['id'],status='generating');self.save(user,job)
                download=None
                while download is None:
                    self.validate(user,job,check)
                    result=await self.request(client,'GET',CAR+'/gw/web/youzan.trades.export/3.0.0/get',
                        params={**self.common(credentials),'page':1,'size':20,'kdt_id':job['shop_id'],'biz_type':'order'})
                    page=1
                    while True:
                        items=result.get('list',[]) if isinstance(result,dict) else []
                        rows=[r for r in items if str(r.get('id'))==job['upstream_id'] and str(r.get('kdtId'))==job['shop_id']]
                        if rows or not result.get('hasNext'):break
                        page+=1
                        result=await self.request(client,'GET',CAR+'/gw/web/youzan.trades.export/3.0.0/get',
                            params={**self.common(credentials),'page':page,'size':20,'kdt_id':job['shop_id'],'biz_type':'order'})
                    if not rows:raise AuthFailure('export_not_found','导出列表未找到原任务，请稍后按 job_id 续接，勿重复创建。',409)
                    row=rows[0]
                    if row.get('exportState')==10 and row.get('url'):
                        download={'url':row['url'],'token':row.get('token'),'filename':row.get('fileName',''),
                                  'created_at_label':dt.datetime.fromtimestamp(int(row.get('createTime',job['created_at'])),dt.timezone(dt.timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')};break
                    if row.get('exportState')!=1:raise AuthFailure('export_failed','有赞导出任务未成功，请检查平台任务状态。',409)
                    await self.sleep(3)
                job['status']='ready';self.save(user,job)
                # Captured account SMS requests use the export page's Bifrost/
                # Carmen CSRF, not the CRM page's csrf and not a login refresh.
                account_csrf=await self.export_csrf(client,credentials)
                state=await self.request(client,'GET',ACCOUNT+'/api/captcha/sms/cache.json',
                    params={'operationType':'ORDER_GOODS_EXPORT','csrf_token':account_csrf})
                self.validate(user,job,check)
                if state.get('method')=='NO_CERT':return await self.download(user,job,download,check)
                if state.get('method')!='SMS_CERT':raise AuthFailure('verification_unsupported','有赞要求其他验证方式，请人工处理。',409)
                if not interactive:return {'status':'verification_client_required','job_id':job['job_id'],
                    'error':{'code':'verification_client_required','message':'导出已生成，需要短信验证；请在已更新的桌面客户端用 job_id 续接。'}}
                with self.youzan.repo.transaction(write=False) as records:
                    account=records['connections'].get(owner_key(user),{}).get('account','')
                if not re.fullmatch(r'\d{11}',account):raise AuthFailure('verification_mobile_required','当前有赞绑定账号未提供可用的验证手机号。',409)
                # The official page SDK obtains a fresh ticket and sends SMS.
                # Supported sliders reuse the login encoder and native SDK submission.
                try:
                    async with self.youzan.browser_slots if hasattr(self.youzan,'browser_slots') else nullcontext():
                        sent=await self.sms_sender(client,credentials,download,account,lambda:self.validate(user,job,check))
                    if sent.get('status') in ('slider_required','challenge_required'):
                        return self.mark_verification_pending(user,job,sent['status'])
                    if sent.get('status')!='sent':raise ValueError()
                    # SMS and the subsequent code check must use the same SDK session.
                    account_csrf=next((cookie.value for cookie in client.cookies.jar if cookie.name=='bifrost_csrf_token'),account_csrf)
                except (AuthFailure,ValueError) as error:
                    return {'status':'verification_send_failed','job_id':job['job_id'],'error':{
                        'code':error.code if isinstance(error,AuthFailure) else 'youzan_sms_send_failed',
                        'message':error.message if isinstance(error,AuthFailure) else '有赞未确认短信发送成功；原导出任务已保留，未进入验证码倒计时。'}}
                self.validate(user,job,check)
                cookies=httpx.Cookies(client.cookies)
                user_agent=client.headers['User-Agent']
                async def submit(code,validate):
                    async with self.youzan.operation_guard(user) if hasattr(self.youzan,'operation_guard') else nullcontext():
                        self.validate(user,job,validate)
                        async with self.client(credentials) as verification_client:
                            verification_client.cookies=cookies
                            verification_client.headers['User-Agent']=user_agent
                            try:
                                verified=await self.request(verification_client,'POST',ACCOUNT+'/api/captcha/sms/check.json',
                                    data={'biz':'trade_export_double_check','mobile':account,'platform':'pc','smsCaptcha':code,'csrf_token':account_csrf})
                                if not isinstance(verified,dict) or verified.get('success') is not True:raise ValueError()
                            except AuthFailure as error:
                                if error.code!='youzan_export_rejected':raise
                                raise AuthFailure('verification_invalid','有赞未通过本次验证码。',409) from None
                            except ValueError:raise AuthFailure('verification_invalid','有赞未通过本次验证码。',409) from None
                            recheck=await self.request(verification_client,'GET',ACCOUNT+'/api/captcha/sms/cache.json',
                                params={'operationType':'ORDER_GOODS_EXPORT','csrf_token':account_csrf})
                            if recheck.get('method')!='NO_CERT':raise AuthFailure('verification_invalid','有赞尚未确认下载验证通过。',409)
                    return await self.download(user,job,download,validate)
                challenge=self.verifications.issue(context,channel='youzan',purpose='有赞订单导出 · '+job.get('template',TEMPLATE),
                    destination=account[:3]+'****'+account[-4:],submitter=submit,validate=lambda:self.validate(user,job,check))
                job.update(status='verification_required',needs_processing=False,challenge_id=challenge['challenge_id']);self.save(user,job)
                return {**challenge,'job_id':job['job_id'],'template':job.get('template',TEMPLATE),'message':'短信验证码已发送，请立即调用 interaction.verification，等待客户端输入。'}

    async def download(self,user,job,download,check):
        self.validate(user,job,check)
        # Built-in exports return Order/Goods CSV URLs joined by literal commas.
        # Validate every URL before requesting any of them; never forward shop cookies.
        urls=download['url'].split(',')
        filenames=download.get('filename','').split(',')
        for url in urls:
            parts=urlsplit(url)
            if (parts.scheme!='https' or parts.hostname!='yz-trade-private.yzcdn.cn' or parts.port not in (None,443)
                    or parts.username or parts.password or not parts.path.startswith('/private_file/trade_export/')):
                raise AuthFailure('export_download_denied','有赞返回的下载地址不在允许范围。',502)
        if len(urls)>1 and job.get('template',TEMPLATE)!=SYSTEM_TEMPLATE:
            raise AuthFailure('export_download_failed','财务模板返回了多个文件，未将其当作固定6列表，请核对原导出任务。',502)
        # Preserve native CSVs separately. Joining order totals onto item rows here
        # would invite repeated sums and silently change the platform's output.
        downloaded=[];size=0
        try:
            async with httpx.AsyncClient(transport=self.transport,trust_env=False,follow_redirects=False,timeout=120) as client:
                for index,url in enumerate(urls):
                    parts=urlsplit(url)
                    params=None if 'token' in parse_qs(parts.query) else ({'token':download['token']} if download.get('token') else None)
                    data=bytearray()
                    async with client.stream('GET',url,params=params) as response:
                        if response.status_code!=200:
                            raise AuthFailure('export_download_failed',f'订单文件下载返回HTTP {response.status_code}；原任务已保留，不能当成账号权限不足或重新创建任务。',502)
                        async for chunk in response.aiter_bytes():
                            self.validate(user,job,check)
                            data.extend(chunk);size+=len(chunk)
                            if size>512*1024*1024:raise ValueError()
                    text=bytes(data).decode('utf-8-sig');reader=csv.reader(io.StringIO(text),strict=True);headers=next(reader)
                    if job.get('template',TEMPLATE)==TEMPLATE:
                        if headers!=job.get('headers',HEADERS):raise ValueError()
                        kind='goods'
                    else:
                        columns=set(headers)
                        goods={'订单号','归属店铺','商品名称','规格编码','商品一级分类','商品二级分类',
                            '商品三级分类','商品四级分类','商品数量','商品实际成交金额','商品退款状态','商品已退款金额'}<=columns
                        orders={'订单号','订单状态','归属店铺','订单创建时间','买家付款时间','交易成功时间','付款方式'}<=columns
                        if not goods and not orders:raise ValueError()
                        kind='combined' if goods and orders else 'goods' if goods else 'orders'
                    count=0
                    for row in reader:
                        if len(row)!=len(headers):raise ValueError()
                        count+=1
                    downloaded.append({'data':bytes(data),'headers':headers,'rows':count,'kind':kind,
                        'original_filename':filenames[index] if len(filenames)==len(urls) else ''})
            if job.get('template',TEMPLATE)==SYSTEM_TEMPLATE:
                kinds={item['kind'] for item in downloaded}
                if 'combined' not in kinds and not {'orders','goods'}<=kinds:raise ValueError()
        except (httpx.HTTPError,UnicodeError,ValueError,StopIteration,csv.Error):
            raise AuthFailure('export_download_failed','订单CSV下载或字段校验失败，原导出任务已保留。',502) from None
        self.validate(user,job,check)
        frame={'cache_directory':str(self.files.cache(user)), 'cache_retention_seconds': self.files.retention_seconds('cache'),
               'cache_identity':{'user_id':user['id'],'workspace_id':user['workspace_id']}}
        def store():
            receipts=[]
            for item in downloaded:
                with CachedDataset(frame,'youzan/order-export',{'job_id':job['job_id'],'shop_id':job['shop_id'],
                    'start_time':job['start_time'],'end_time':job['end_time'],'template':job.get('template',TEMPLATE),
                    'kind':item['kind']},format='csv') as dataset:
                    dataset.append(item['data'])
                    dataset.metadata.update(count=item['rows'],total=item['rows'],complete=True,pages=1,
                        file_type='csv',encoding='utf-8-sig',headers=item['headers'],kind=item['kind'],
                        rows=item['rows'],original_filename=item['original_filename'])
                    dataset.save()
                    receipts.append(dict(dataset.metadata))
            return receipts
        receipts=await asyncio.to_thread(store)
        self.validate(user,job,check)
        primary=next(item for item in receipts if item['kind'] in ('goods','combined'))
        result={**primary,'status':'downloaded','job_id':job['job_id'],'template':job.get('template',TEMPLATE),
                'start_time':job['start_time'],'end_time':job['end_time']}
        if len(receipts)>1:
            result.update(files=receipts,file_count=len(receipts),data_layout='orders_and_goods',join_key='订单号',
                rows=sum(item['rows'] for item in receipts if item['kind'] in ('goods','combined')),
                order_rows=sum(item['rows'] for item in receipts if item['kind']=='orders'))
        job.update(status='downloaded',needs_processing=False,receipt=result);self.save(user,job)
        return result
