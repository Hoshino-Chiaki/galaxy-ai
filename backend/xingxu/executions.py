"""Account-owned, durable execution events. Never store prompts, tool inputs or results."""
import contextvars
import copy
import json
import os
import re
import stat
import threading
import time
import uuid
from collections import Counter

from .account_storage import Accounts, atomic_json, locked, read_bytes, read_json
from .auth import AuthFailure

LIVE = {'running', 'queued', 'waiting', 'cancelling'}
TOOL_LIVE = {'queued', 'running'}
CURRENT_TOOL = contextvars.ContextVar('galaxy_execution_tool', default=None)


def code(value, default='execution_failed'):
    return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,80}', value) else default


def error_info(value, layer):
    return {'code': code(value), 'layer': layer, 'message': {
        'tool': '工具调用未成功，请查看错误码。', 'runtime': 'AI 执行器未完成本轮任务。',
        'storage': '对话保存未完成，已执行的工具记录仍保留。',
        'service': '执行已中断，未自动重跑。'}[layer]}


def tool_error_code(result, depth=0):
    """Read only known result envelopes, never copy upstream messages or data."""
    if not isinstance(result, dict) or depth > 4: return None
    for key in ('error', 'cleanup_error'):
        error = result.get(key)
        if isinstance(error, dict) and code(error.get('code'), ''):
            return code(error['code'])
    errors = result.get('errors')
    if isinstance(errors, list):
        for error in errors[:100]:
            if isinstance(error, dict) and code(error.get('code'), ''):
                return code(error['code'])
    found = tool_error_code(result.get('data'), depth + 1)
    if found: return found
    shops = result.get('shops')
    if isinstance(shops, list):
        for shop in shops[:100]:
            found = tool_error_code(shop, depth + 1)
            if found: return found
    return None


def safe_command(value):
    # Dispatcher builds this from validated operation names, never --input bodies.
    if not isinstance(value, str) or not re.fullmatch(r'galaxy-cli [A-Za-z0-9_.+ -]{1,150}', value):
        return 'galaxy-cli'
    return value


def report_tool_progress(**values):
    """Internal backend hook for batch/page counters; not an AI-callable tool."""
    current = CURRENT_TOOL.get()
    if current:
        handle, identifier = current
        handle.progress(identifier, values)


class ExecutionJournal:
    def __init__(self, directory):
        self.accounts = Accounts(directory)
        self.instance = str(uuid.uuid4())
        self.active = {}
        self.lock = threading.RLock()

    @staticmethod
    def key(user, identifier):
        return user['workspace_id'], user['id'], str(uuid.UUID(str(identifier)))

    def directory(self, user):
        return self.accounts.path(user, 'tasks/executions')

    def _read_events(self, user, identifier):
        path = self.directory(user)/(str(uuid.UUID(str(identifier)))+'.jsonl')
        try:raw = read_bytes(path)
        except FileNotFoundError:return []
        events=[]
        for line in raw.splitlines(keepends=True):
            if not line.endswith(b'\n'):break
            events.append(json.loads(line))
        return events

    @staticmethod
    def _apply(state, event):
        data = event['data']
        if event['type'] == 'run.started':
            state = {**data, 'tools': {}}
        elif state is not None:
            if event['type'].startswith('tool.'):
                identifier = data['id']
                state['tools'][identifier] = {**state['tools'].get(identifier, {}), **data}
            else:state.update(data)
        if state is not None:state.update(seq=event['seq'], updated_at=event['at'])
        return state

    def _load(self, user, identifier):
        state = None
        for event in self._read_events(user, identifier):state = self._apply(state, event)
        if state is None or (state.get('user_id'),state.get('workspace_id')) != (user['id'],user['workspace_id']):
            raise AuthFailure('not_found', '执行记录不存在。', 404)
        return state

    def _index(self, user, state):
        directory = self.directory(user)
        with locked(directory/'.index.lock'):
            values = read_json(directory/'index.json', {})
            values[state['request_id']] = {**self.summary(state), 'instance': state['instance']}
            atomic_json(directory/'index.json', values)

    def _append(self, user, state, kind, data):
        event={'seq':state.get('seq',0)+1,'at':time.time(),'type':kind,'data':data}
        path=self.directory(user)/(state['request_id']+'.jsonl')
        encoded=json.dumps(event,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()+b'\n'
        with locked(path.with_suffix('.lock')):
            fd=os.open(path,os.O_RDWR|os.O_APPEND|os.O_CREAT|os.O_NOFOLLOW,0o600)
            try:
                info=os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise RuntimeError('Invalid execution log')
                if info.st_size and os.pread(fd,1,info.st_size-1)!=b'\n':
                    raw=os.pread(fd,info.st_size,0);os.ftruncate(fd,raw.rfind(b'\n')+1)
                with os.fdopen(fd,'ab',closefd=False) as stream:
                    stream.write(encoded);stream.flush();os.fsync(fd)
            finally:os.close(fd)
        replacement=self._apply(state,event)
        if replacement is not state:state.clear();state.update(replacement)
        return event

    def begin(self, user, identifier, conversation, entry_point, run=None):
        key=self.key(user,identifier)
        with self.lock:
            if key in self.active:raise AuthFailure('request_busy','此请求正在执行。',409)
            try:previous=self._load(user,key[-1])
            except AuthFailure as failure:
                if failure.code!='not_found':raise
                previous={}
            state={'request_id':key[-1],'seq':previous.get('seq',0)}
            self._append(user,state,'run.started',{
                'schema_version':1,'request_id':key[-1],'conversation_id':str(conversation),
                'user_id':user['id'],'workspace_id':user['workspace_id'],'instance':self.instance,
                'attempt':previous.get('attempt',0)+1,'entry_point':entry_point,
                'status':'running','phase':'preparing','created_at':time.time(),'finished_at':None,
                'error':None,'model_calls':0,'tools_completed':0,'queue_position':None})
            handle=ExecutionHandle(self,copy.deepcopy(user),state,run)
            self.active[key]=handle
            try:self._index(user,state)
            except Exception:
                self.active.pop(key,None)
                raise
            return handle

    def _state(self, user, identifier):
        key=self.key(user,identifier)
        if key in self.active:return self.active[key].snapshot()
        state=self._load(user,key[-1])
        if state['status'] in LIVE:
            # Lazy recovery is account-scoped; a restart never replays business actions.
            reason='service_restarted' if state['instance']!=self.instance else 'execution_interrupted'
            for tool in list(state['tools'].values()):
                if tool['status'] in TOOL_LIVE:
                    self._append(user,state,'tool.finished',{'id':tool['id'],'status':'interrupted',
                        'finished_at':time.time(),'error':error_info(reason,'service')})
            self._append(user,state,'run.finished',{'status':'interrupted','phase':'finished',
                'finished_at':time.time(),'error':error_info(reason,'service')})
            self._index(user,state)
        return state

    @staticmethod
    def tool_view(tool, now=None):
        row=copy.deepcopy(tool);now=now or time.time()
        start=row.get('started_at') or row['created_at']
        row['elapsed_ms']=max(0,round(((row.get('finished_at') or now)-start)*1000))
        return row

    def summary(self, state):
        now=time.time();tools=list(state.get('tools',{}).values())
        result={k:copy.deepcopy(state.get(k)) for k in ('schema_version','request_id','conversation_id','attempt',
            'entry_point','status','phase','created_at','updated_at','finished_at','seq','error','model_calls','tools_completed','queue_position')}
        counts=Counter(t['status'] for t in tools)
        result['counts']={k:counts[k] for k in ('queued','running','success','partial','error','denied','cancelled','interrupted')}
        result['tool_count']=len(tools)
        result['current_tools']=[self.tool_view(t,now) for t in tools if t['status'] in TOOL_LIVE]
        result['latest_tool']=self.tool_view(tools[-1],now) if tools else None
        result['has_tool_errors']=bool(counts['error'] or counts['denied'] or counts['partial'])
        result['partial_results']=bool(counts['partial'] or state.get('error') and counts['success'])
        result['elapsed_ms']=max(0,round(((state.get('finished_at') or now)-state['created_at'])*1000))
        return result

    def listing(self, user, limit=10):
        with self.lock:
            index=read_json(self.directory(user)/'index.json',{})
            rows=[]
            for identifier,stored in index.items():
                if stored['status'] in LIVE:
                    rows.append(self.summary(self._state(user,identifier)))
                else:rows.append({k:v for k,v in stored.items() if k!='instance'})
            rows.sort(key=lambda row:row['created_at'],reverse=True)
            active=[row for row in rows if row['status'] in LIVE]
            recent=[row for row in rows if row['status'] not in LIVE][:limit]
            return {'schema_version':1,'display':'execution' if active else 'usage',
                'server_now_ms':round(time.time()*1000),'active':active,'recent':recent}

    def detail(self, user, identifier, offset=0, limit=100):
        with self.lock:
            state=self._state(user,identifier);tools=list(state['tools'].values())
            return {**self.summary(state),'tools':[self.tool_view(t) for t in tools[offset:offset+limit]],
                'offset':offset,'has_more':offset+limit<len(tools)}

    def events(self, user, identifier, after=0, limit=100):
        with self.lock:
            self._state(user,identifier)
            events=[e for e in self._read_events(user,identifier) if e['seq']>after]
            page=events[:limit]
            return {'request_id':str(identifier),'events':page,'next_seq':page[-1]['seq'] if page else after,
                'has_more':len(events)>limit}


class ExecutionHandle:
    def __init__(self, journal, user, state, run):
        self.journal,self.user,self.state,self.run=journal,user,state,run

    def snapshot(self):
        state=copy.deepcopy(self.state)
        if self.run is not None:
            state.update(model_calls=self.run.model_calls,tools_completed=self.run.tools_completed,
                queue_position=self.run.queue_position)
        return state

    def emit(self, kind, data):
        with self.journal.lock:
            if self.state['status'] not in LIVE:return
            self.journal._append(self.user,self.state,kind,data)

    def phase(self, phase, queue_position=None):
        status={'queued':'queued','waiting':'waiting','stopping':'cancelling'}.get(phase,'running')
        if (self.state['phase'],self.state.get('queue_position'))!=(phase,queue_position):
            self.emit('run.phase',{'phase':phase,'status':status,'queue_position':queue_position})

    def queued(self, label):
        identifier=str(uuid.uuid4())
        self.emit('tool.queued',{'id':identifier,'command':'galaxy-cli','label':label,'status':'queued',
            'created_at':time.time(),'started_at':None,'finished_at':None,'error':None,'progress':None})
        return identifier

    def tool_state(self, identifier, status, event):
        update={'id':identifier,'status':status,'command':safe_command(event.get('command'))}
        if status=='running':update['started_at']=time.time()
        self.emit('tool.'+status,update)

    def progress(self, identifier, values):
        progress={k:v for k,v in values.items() if k in ('current','total','page','total_pages','batch','total_batches','rows')
            and type(v) is int and v>=0}
        if values.get('unit') in ('rows','pages','batches','items'):progress['unit']=values['unit']
        if progress and self.state['tools'].get(identifier,{}).get('progress')!=progress:
            self.emit('tool.progress',{'id':identifier,'progress':progress})

    def tool_finished(self, identifier, event):
        result=event.get('result') or {};status=event.get('status','error')
        if not isinstance(result,dict):result={}
        if status in ('success','error') and result.get('partial') is True:status='partial'
        elif status=='success' and (result.get('success') is False or result.get('ok') is False or result.get('error')):status='error'
        status=status if status in ('success','partial','error','denied','cancelled','interrupted') else 'error'
        safe_error=error_info(tool_error_code(result),'tool') if status in ('error','denied','partial') else None
        self.emit('tool.finished',{'id':identifier,'status':status,'finished_at':time.time(),
            'command':safe_command(event.get('command')),'tool_event_id':str(event['id']) if event.get('id') and re.fullmatch(r'[0-9a-f-]{36}',str(event['id'])) else None,
            'error':safe_error})

    def fail_tool(self, identifier, error_code, *, cancelled=False):
        self.emit('tool.finished',{'id':identifier,'status':'cancelled' if cancelled else 'error',
            'finished_at':time.time(),'error':None if cancelled else error_info(error_code,'tool')})

    def finish(self, status, error_code=None, layer='runtime'):
        with self.journal.lock:
            if self.state['status'] not in LIVE:return
            for tool in list(self.state['tools'].values()):
                if tool['status'] in TOOL_LIVE:
                    if status=='interrupted':
                        self.emit('tool.finished',{'id':tool['id'],'status':'interrupted',
                            'finished_at':time.time(),'error':error_info('execution_interrupted','service')})
                    else:self.fail_tool(tool['id'],'execution_ended',cancelled=status=='cancelled')
            counters={}
            if self.run is not None:counters={'model_calls':self.run.model_calls,'tools_completed':self.run.tools_completed}
            self.emit('run.finished',{'status':status,'phase':'finished','finished_at':time.time(),
                'error':error_info(error_code,layer) if error_code else None,**counters})
            try:self.journal._index(self.user,self.state)
            finally:self.journal.active.pop(self.journal.key(self.user,self.state['request_id']),None)
