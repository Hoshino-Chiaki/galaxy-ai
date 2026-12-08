"""Workspace-shared applications and merchant roots. Credentials never enter tools."""
import copy
import time
import uuid
from pathlib import Path

from ..account_storage import atomic_json, folder, locked, read_json
from ..auth import AuthFailure
from .service_keys import fingerprint, account_ids

MANAGE = 'douyin:app:configure'


class SharedPool:
    def __init__(self, service):
        self.service = service

    def root(self, user):
        return self.service._app_root(user)

    def state(self, user):
        state = read_json(self.root(user) / 'pool.json', {'version':1,'entries':{}})
        if state.get('version') != 1 or not isinstance(state.get('entries'),dict):
            raise AuthFailure('douyin_pool_invalid','抖音账号池配置损坏，请管理员检查。',503)
        if any(e.get('workspace_id') != user['workspace_id'] or e.get('id') != key
               for key,e in state['entries'].items()):
            raise AuthFailure('douyin_scope_denied','抖音账号池归属异常，拒绝读取。',403)
        return state

    @staticmethod
    def require_manager(user):
        # 权限点：共享应用、密钥及商户绑定必须由账号池管理权限控制。
        if MANAGE not in user.get('permissions',[]):
            raise AuthFailure('forbidden','没有管理公司抖音账号池的权限。',403)

    @staticmethod
    def public(entry, *, manager=False):
        fields = ('id','name','client_key','account_ids','default_account_id','enabled','revision','updated_at')
        value = {k:copy.deepcopy(entry[k]) for k in fields}
        value.update(has_secret=bool(entry.get('credentials')),shared=True)
        if manager: value['verification'] = entry.get('verification',{'status':'not_checked'})
        return value

    def list(self, user, *, manager=False):
        if manager:self.require_manager(user)
        elif not any(p.startswith('douyin:') for p in user.get('permissions',[])):
            raise AuthFailure('forbidden','没有抖音工具权限。',403)
        entries=self.state(user)['entries'].values()
        values=[]
        for entry in entries:
            if not manager and not entry['enabled']:continue
            value=self.public(entry,manager=manager)
            check=read_json(self.root(user)/'pool-runtime'/entry['id']/'verification.json',{})
            value['verification']=({k:v for k,v in check.items() if k!='revision'}
                                   if check.get('revision')==fingerprint(entry) else {'status':'not_checked'})
            values.append(value)
        return {'shared':True,'entries':values,
                'can_manage':MANAGE in user.get('permissions',[])}

    def save(self, user, body, identifier=None):
        self.require_manager(user)
        root=self.root(user)
        with locked(root/'.pool.lock'):
            state=self.state(user)
            old=state['entries'].get(identifier) if identifier else None
            if identifier and not old:raise AuthFailure('not_found','抖音账号池条目不存在。',404)
            if old and body.get('revision') != old['revision']:
                raise AuthFailure('douyin_pool_conflict','配置已被修改，请重新读取后再保存。',409)
            if not old and body.get('revision'):
                raise AuthFailure('invalid_input','新建条目不接受 revision。',400)
            key=body['client_key'].strip()
            if not key or len(key)>128 or not all(c.isascii() and (c.isalnum() or c in '_-') for c in key):
                raise AuthFailure('invalid_input','APPID 格式无效。',400)
            if any(e['id']!=identifier and e['client_key']==key for e in state['entries'].values()):
                raise AuthFailure('douyin_pool_duplicate','该 APPID 已在账号池中，请修改原条目。',409)
            secret=body.get('client_secret')
            if secret is None and old and old['client_key']==key:
                credentials=old['credentials']
            else:
                if not isinstance(secret,str) or not secret.strip() or len(secret)>256:
                    raise AuthFailure('invalid_input','新建或更换 APPID 时必须填写 AppSecret。',400)
                credentials=self.service._encrypt({'client_secret':secret.strip()})
            ids=account_ids(body['account_ids'])
            default=body.get('default_account_id') or (ids[0] if len(ids)==1 else '')
            if default and default not in ids:raise AuthFailure('invalid_input','默认商户必须在绑定范围内。',400)
            name=body.get('name','').strip()
            if not 1<=len(name)<=80:raise AuthFailure('invalid_input','账号池名称须为1至80字。',400)
            enabled=body.get('enabled',True)
            if type(enabled) is not bool:raise AuthFailure('invalid_input','enabled 必须为布尔值。',400)
            identifier=identifier or str(uuid.uuid4())
            entry={'id':identifier,'workspace_id':user['workspace_id'],'name':name,'client_key':key,
                   'credentials':credentials,'account_ids':ids,'default_account_id':default,'enabled':enabled,
                   'revision':uuid.uuid4().hex,'updated_at':int(time.time()),'updated_by':user['id']}
            state['entries'][identifier]=entry
            atomic_json(root/'pool.json',state)
        return self.public(entry,manager=True)

    def delete(self,user,identifier,revision):
        self.require_manager(user)
        with locked(self.root(user)/'.pool.lock'):
            state=self.state(user);old=state['entries'].get(identifier)
            if not old:raise AuthFailure('not_found','账号池条目不存在。',404)
            if old['revision']!=revision:raise AuthFailure('douyin_pool_conflict','配置已变化，请重新读取。',409)
            del state['entries'][identifier]
            atomic_json(self.root(user)/'pool.json',state)
        return {'ok':True,'id':identifier}

    def select(self,user,account_id=None,connection_id=None):
        if not any(p.startswith('douyin:') for p in user.get('permissions',[])):
            raise AuthFailure('forbidden','没有抖音工具权限。',403)
        entries=[e for e in self.state(user)['entries'].values() if e['enabled']]
        if connection_id:
            entries=[e for e in entries if e['id']==connection_id]
            if not entries:raise AuthFailure('douyin_connection_required','所选共享账号不存在或已停用。',409)
        if account_id:entries=[e for e in entries if account_id in e['account_ids']]
        if not entries:raise AuthFailure('douyin_connection_required','没有可用的共享抖音应用或商户不在账号池绑定范围内。',409)
        if len(entries)!=1:raise AuthFailure('douyin_connection_required','存在多个共享应用，请先确认范围并传 connection_id。',409)
        entry=entries[0];ids=entry['account_ids']
        selected=account_id or (ids[0] if len(ids)==1 else None)
        if selected is None:raise AuthFailure('douyin_account_required','存在多个商户，请先确认范围并传 account_id。',409)
        secret=self.service._decrypt(entry['credentials'])['client_secret']
        return {'client_key':entry['client_key'],'client_secret':secret,'account_id':selected,
                'connection_id':entry['id'],'revision':fingerprint(entry),
                'token_root':folder(folder(self.root(user)/'pool-runtime')/entry['id'])}

    def legacy_entry(self,user):
        entries=list(self.state(user)['entries'].values())
        if len(entries)>1:raise AuthFailure('douyin_pool_required','存在多个共享应用，请使用 /api/v1/douyin/pool 管理。',409)
        return entries[0] if entries else None

    def summary(self,user):
        listing=self.list(user);entries=listing['entries'];single=entries[0] if len(entries)==1 else {}
        return {'configured':bool(entries),'mode':'shared','shared':True,'connections':entries,
                'account_ids':single.get('account_ids',[]),'default_account_id':single.get('default_account_id',''),
                'client_key':single.get('client_key',''),'has_secret':single.get('has_secret',False),
                'live_verified':False,'verification':single.get('verification',{'status':'not_checked'}),
                'can_configure':listing['can_manage'],'can_configure_application':listing['can_manage']}

    def checked(self,user,identifier,revision,result):
        with locked(self.root(user)/'.pool.lock'):
            state=self.state(user);entry=state['entries'].get(identifier)
            if not entry or fingerprint(entry)!=revision:raise AuthFailure('douyin_connection_changed','账号池配置已变化，请重试。',409)
            # Verification is deliberately outside the configuration fingerprint:
            # checking a connection must not invalidate simultaneous queries.
            atomic_json(self.root(user)/'pool-runtime'/identifier/'verification.json',{**result,'revision':revision})
