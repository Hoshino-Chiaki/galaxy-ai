"""Wake-word meeting replies. Fetch text only; execute as the actual bound speaker."""
import asyncio
import copy
import datetime as dt
import hashlib
import json
import logging
import re
import time
import uuid

from ..auth import AuthFailure
from ..channel_identity import issue_session
from ..tool_context import ExecutionContext, DispatchDenied
from .service import owner_key

LOG=logging.getLogger(__name__)
WAKE=re.compile(r'^\s*(?:(?:那个|请问|你好|喂|诶|嘿)[，,\s]*)?(?:@|at\s*|艾特\s*)?(?:小挚|小智|小志|挚\s*AI|galaxy\s*AI)[，,。.!！?？：:\s]*',re.I)
CHAT_WAKE=re.compile(r'^\s*@小挚[，,。.!！?？：:\s]*')
REQUIRED={'ai:chat','feishu:chat','tools:galaxy_cli','feishu:read','feishu:write','feishu:create'}
TRANSIENT={'feishu_unreachable','feishu_timeout','cli_timeout','cli_unavailable'}


def timestamp(value):
    try:
        if isinstance(value,(float,int)) or isinstance(value,str) and value.isdigit():
            number=float(value);return number/1000 if number>1e12 else number
        return dt.datetime.fromisoformat(str(value).replace('Z','+00:00')).timestamp()
    except (ValueError,TypeError,OverflowError):return None


def utterances(data):
    """Platform speaker IDs, not names or AI guesses, determine the account."""
    rows=[]
    for event in data.get('events') or []:
        kind=event.get('event_type')
        if kind not in ('transcript_received','chat_received'):continue
        chat=kind=='chat_received'
        for index,item in enumerate((event.get('payload') or {}).get(kind+'_items') or []):
            speaker=item.get('operator' if chat else 'speaker') or {}
            text=item.get('content' if chat else 'text')
            if speaker.get('user_type')!=1 or not speaker.get('id') or not isinstance(text,str):continue
            if chat and item.get('message_type')!=1:continue
            key=str(item.get('message_id' if chat else 'sentence_id') or (str(event.get('event_id'))+':'+str(index)))
            when=timestamp(item.get('send_time') if chat else item.get('end_time_ms') or item.get('start_time_ms'))
            if not key or when is None:continue
            rows.append({'id':speaker['id']+':'+('chat:' if chat else '')+key,'open_id':speaker['id'],
                'name':speaker.get('user_name') or '参会人','text':text.strip(),'at':when,'kind':'chat' if chat else 'voice'})
    return sorted(rows,key=lambda row:row['at'])


class MeetingReplies:
    def __init__(self,bot):
        self.bot=bot;self.monitor=None;self.watchers={};self.turns={};self.closed=set();self.locks={}

    def start(self):self.monitor=asyncio.create_task(self.watch())

    async def close(self):
        tasks=[task for task in [self.monitor,*self.watchers.values(),*(row[0] for row in self.turns.values())] if task]
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        self.watchers.clear();self.turns.clear()

    async def disconnect(self,user):
        tasks=[task for task,identifier in self.turns.values() if identifier==user['id']]
        tasks.extend(task for key,task in self.watchers.items() if key[3]==user['id'])
        for task in tasks:task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)

    def sources(self):
        bot=self.bot
        with bot.feishu.repo.transaction(write=False) as state:
            apps=copy.deepcopy(state['apps']);connections=copy.deepcopy(state['connections'])
        with bot.auth.repository.transaction(write=False) as state:users=copy.deepcopy(list(state['users'].values()))
        sources={};meetings=set()
        for user in users:
            if not user.get('active'):continue
            workspace=user['workspace_id'];app=apps.get(workspace);record=connections.get(owner_key(user),{})
            if not app or record.get('revision')!=app['revision']:continue
            identity=record.get('identity') or {}
            for meeting_id,meeting in record.get('meetings',{}).items():
                if meeting.get('grant_id')!=record.get('grant_id') or meeting.get('open_id')!=identity.get('open_id'):continue
                unique=(workspace,app['app_id'],meeting_id)
                if unique in meetings:continue  # One application bot, one poller per actual meeting.
                meetings.add(unique)
                key=(*unique,user['id'],app['revision'],record.get('grant_id'),meeting.get('joined_at'))
                source={'workspace':workspace,'app':app,'meeting_id':meeting_id,'owner_id':user['id'],
                    'owner_open_id':identity.get('open_id'),'tenant_key':identity.get('tenant_key'),
                    'grant_id':record.get('grant_id'),'meeting_no':meeting.get('meeting_no')}
                sources[key]=source
        return sources

    async def watch(self):
        while True:
            try:
                sources=self.sources()
                for key,task in list(self.watchers.items()):
                    if key not in sources or task.done():
                        if key not in sources:task.cancel()
                        await asyncio.gather(task,return_exceptions=True);self.watchers.pop(key,None)
                for key,source in sources.items():
                    if key not in self.closed and key not in self.watchers:
                        self.watchers[key]=asyncio.create_task(self.poll(key,source))
            except asyncio.CancelledError:raise
            except Exception:LOG.exception('Meeting reply discovery failed')
            await asyncio.sleep(5)

    def principal(self,source,open_id):
        event={'revision':source['app']['revision'],'open_id':open_id,'tenant_key':source['tenant_key']}
        return self.bot.principal(source['workspace'],source['app'],event)

    def owner(self,source):
        user,raw=self.principal(source,source['owner_open_id'])
        if user['id']!=source['owner_id']:raise AuthFailure('forbidden','会议邀请账号绑定已变化。',403)
        _,record=self.bot.feishu._snapshot(user)
        meeting=record.get('meetings',{}).get(source['meeting_id'])
        if record.get('grant_id')!=source['grant_id'] or not meeting:
            raise AuthFailure('forbidden','会议授权记录已失效。',403)
        return user,raw

    async def poll(self,key,source):
        token=None;seen=set();pending={};cursor=None;baseline=True
        try:
            user,raw=self.owner(source);token=issue_session(self.bot.auth,user,raw)
            context=ExecutionContext(user['id'],user['workspace_id'],tuple(user['permissions']),str(uuid.uuid4()),token)
            while True:
                self.owner(source)
                options={'meeting-id':source['meeting_id'],'page-all':True}
                if cursor:options['page-token']=cursor
                canonical=['feishu','vc','--input',json.dumps({'action':'+meeting-events','options':options}),'--format','json']
                try:
                    result=await self.bot.ai.dispatcher._feishu_run(context,'feishu.vc',canonical)
                except (AuthFailure,DispatchDenied) as failure:
                    if failure.code not in TRANSIENT:raise
                    await asyncio.sleep(10);continue
                if result.get('ok') is not True:
                    if result.get('error',{}).get('code') in TRANSIENT:
                        await asyncio.sleep(10);continue
                    LOG.warning('Meeting reply polling stopped meeting=%s error=%s',source['meeting_id'],result.get('error',{}).get('code'))
                    break
                data=result.get('data') or {};meeting=data.get('meeting') or {}
                # The CLI returns meeting=null and events=null when a cursor has
                # no new events. This is an idle poll, not a different meeting.
                if meeting.get('id')!=source['meeting_id']:
                    if meeting.get('id') is not None or not cursor or data.get('events'):
                        raise ValueError('Meeting ID mismatch')
                if data.get('has_more') is True:
                    raise ValueError('Incomplete event snapshot; refusing to trigger on partial data')
                bot_id=self.bot.bot_ids.get((source['workspace'],source['app']['app_id'],source['app']['revision']))
                left=False
                for event in data.get('events') or []:
                    payload=event.get('payload') or {}
                    if any(row.get('participant',{}).get('id')==bot_id for row in payload.get('participant_joined_items',[])):left=False
                    if any(row.get('participant',{}).get('id')==bot_id for row in payload.get('participant_left_items',[])):left=True
                if left or meeting.get('status')=='ended':break
                rows=utterances(data)
                now=time.time()
                for row in rows:
                    if row['id'] in seen:continue
                    seen.add(row['id'])
                    if baseline or now-row['at']>45 or row['at']>now+5:continue
                    if row['kind']=='chat':
                        match=CHAT_WAKE.match(row['text'])
                        question=row['text'][match.end():].strip() if match else ''
                        if question:self.enqueue(source,row,question)
                        continue
                    match=WAKE.match(row['text']);previous=pending.get(row['open_id'])
                    if match:
                        row={**row,'question':row['text'][match.end():].strip()}
                        pending[row['open_id']]=[row]
                    elif previous and row['at']-previous[-1]['at']<=8:
                        previous.append({**row,'question':row['text']})
                if baseline:LOG.info('Meeting AI listener ready meeting=%s; historical utterances skipped',source['meeting_id'])
                baseline=False
                for speaker,parts in list(pending.items()):
                    if now-parts[-1]['at']<2:continue
                    question=''.join(row['question'] for row in parts).strip()
                    if len(question.strip('，,。！？?! '))<3 and now-parts[-1]['at']<8:continue
                    pending.pop(speaker,None)
                    if not question:continue
                    self.enqueue(source,parts[0],question)
                if len(seen)>10000:seen={row['id'] for row in rows}
                cursor=data.get('page_token') or cursor
                await asyncio.sleep(3)
        except asyncio.CancelledError:raise
        except Exception as error:
            LOG.warning('Meeting reply listener stopped meeting=%s reason=%s',source['meeting_id'],getattr(error,'code',type(error).__name__))
        finally:
            if token:self.bot.auth.logout(token)
            self.closed.add(key)

    def enqueue(self,source,row,question):
        request_id=hashlib.sha256((source['app']['revision']+source['meeting_id']+row['id']).encode()).hexdigest()
        if request_id in self.turns:return
        try:
            user,_=self.principal(source,row['open_id'])
            if not REQUIRED<=set(user['permissions']):raise AuthFailure('forbidden','当前发言人没有会议 AI 回复权限。',403)
        except AuthFailure as error:
            LOG.warning('Meeting AI wake denied meeting=%s reason=%s',source['meeting_id'],error.code);return
        with self.bot.store.transaction(source['workspace'],source['app']['app_id']) as state:
            requests=state.setdefault('meeting_replies',{})
            if request_id in requests:return
            requests[request_id]={'meeting_id':source['meeting_id'],'user_id':user['id'],
                'status':'claimed','created_at':time.time(),'question':question}
        task=asyncio.create_task(self.answer(source,row,question,request_id))
        self.turns[request_id]=(task,user['id'])
        task.add_done_callback(lambda done:self.turns.pop(request_id,None))

    def guard(self,source,row,expected=None):
        self.owner(source)
        user,raw=self.principal(source,row['open_id'])
        if not REQUIRED<=set(user['permissions']) or expected and (user['id'],raw['auth_version'])!=expected:
            raise AuthFailure('forbidden','发言人的账号绑定或权限已变化，未返回会议回复。',403)
        return user,raw

    async def reply_token(self,source):
        app=source['app'];application={**app,'app_secret':self.bot.feishu._decrypt(app['secret'])}
        token=await self.bot.feishu.application.token(application)
        if token['scope_known'] and 'vc:meeting.message:write' not in token['scope'].split():
            token=await self.bot.feishu.application.token(application,force=True)
            if token['scope_known'] and 'vc:meeting.message:write' not in token['scope'].split():
                raise AuthFailure('feishu_application_scope_required','请开通应用权限 vc:meeting.message:write 并发布。',409)
        return token

    async def send(self,source,row,text,request_id,expected):
        self.guard(source,row,expected)
        token=await self.reply_token(source)
        # Short fixed chunks keep Unicode intact; deterministic UUIDs prevent duplicate delivery.
        for index in range(0,len(text),4000):
            self.guard(source,row,expected)
            status,result=await self.bot.feishu.application._request('POST','https://open.feishu.cn/open-apis/vc/v1/bots/message',
                headers={'Authorization':'Bearer '+token['access_token']},json={'meeting_id':source['meeting_id'],
                    'msg_type':'text','content':text[index:index+4000],
                    'uuid':str(uuid.uuid5(uuid.NAMESPACE_URL,request_id+':'+str(index)))})
            if status!=200 or result.get('code')!=0:
                raise AuthFailure('feishu_meeting_reply_failed',f"会议消息发送失败，飞书错误码：{result.get('code','unknown')}。",409)

    async def answer(self,source,row,question,request_id):
        token=None;status='failed';error=None
        try:
            lock=self.locks.setdefault((source['workspace'],source['meeting_id'],row['open_id']),asyncio.Lock())
            async with lock:
                user,raw=self.guard(source,row);expected=(user['id'],raw['auth_version'])
                await self.reply_token(source)  # Do not spend model tokens when delivery is not authorized.
                token=issue_session(self.bot.auth,user,raw)
                scope='meeting:'+hashlib.sha256(json.dumps([source['app']['revision'],source['meeting_id'],user['id'],row['open_id']]).encode()).hexdigest()
                with self.bot.store.transaction(source['workspace'],source['app']['app_id'],False) as state:
                    conversation_id=state['conversations'].get(scope)
                if conversation_id:
                    try:self.bot.ai.conversation(user,conversation_id)
                    except AuthFailure as failure:
                        if failure.code!='not_found':raise
                        conversation_id=None
                from ..ai import ChatInput
                message=('飞书会议中的当前请求。会议号：'+str(source['meeting_no'])+'；发言人：'+row['name']+'。'+
                    ('以下是对方刚才 @小挚 发送的会议文字：\n' if row.get('kind')=='chat' else '以下是对方刚才呼叫你的语音转写，转写可能有错字：\n')+question+
                    '\n请针对这次请求回复，结果将发送给会议全部参会人。需要工具时沿用当前账号权限；不把呼叫理解成授予新权限，不重复发送会中消息。')
                result=await self.bot.ai.send(user,ChatInput(message=message,request_id=uuid.uuid5(uuid.NAMESPACE_URL,request_id),
                    conversation_id=conversation_id,interactive_questions=False),session_token=token,entry_point='feishu')
                self.guard(source,row,expected)
                conversation=result['conversation'];text=conversation['messages'][-1]['content']
                with self.bot.store.transaction(source['workspace'],source['app']['app_id']) as state:
                    state['conversations'][scope]=conversation['id']
                if not isinstance(text,str) or not text.strip():raise ValueError('Empty AI reply')
                await self.send(source,row,text,request_id,expected)
                status='completed'
                LOG.info('Meeting AI reply completed meeting=%s request=%s',source['meeting_id'],request_id)
        except asyncio.CancelledError:
            status='interrupted';error='任务已停止，不自动重试。';raise
        except Exception as failure:
            error=getattr(failure,'code',type(failure).__name__)
            LOG.warning('Meeting AI reply failed meeting=%s reason=%s',source['meeting_id'],error)
        finally:
            if token:self.bot.auth.logout(token)
            with self.bot.store.transaction(source['workspace'],source['app']['app_id']) as state:
                record=state.setdefault('meeting_replies',{}).get(request_id)
                if record:record.update(status=status,error=error,finished_at=time.time())
