"""Read-only owner-scoped polling, event replay and authenticated SSE."""
import asyncio
import json
import time
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from .auth import AuthFailure


def signature(snapshot):
    def row(value):
        return (value['request_id'],value['seq'],value.get('model_calls'),value.get('queue_position'))
    return (snapshot['display'],tuple(row(v) for v in snapshot['active']),tuple(row(v) for v in snapshot['recent']))


def create_router(journal, auth, chat_user, token):
    router=APIRouter(prefix='/api/v1/chat/executions')

    @router.get('')
    def listing(user:Annotated[dict,Depends(chat_user)],limit:int=Query(10,ge=1,le=100)):
        return journal.listing(user,limit)

    @router.get('/stream')
    async def stream(request:Request,user:Annotated[dict,Depends(chat_user)],value:Annotated[str,Depends(token)]):
        async def updates():
            previous=None;sent=0
            while not await request.is_disconnected():
                try:
                    current=(await asyncio.to_thread(auth.identity,value))['user']
                    if (current['id'],current['workspace_id'])!=(user['id'],user['workspace_id']) or 'ai:chat' not in current['permissions']:
                        raise AuthFailure('forbidden','执行状态访问权限已失效。',403)
                except AuthFailure as error:
                    yield 'event: auth_error\ndata: '+json.dumps({'code':error.code})+'\n\n'
                    return
                snapshot=await asyncio.to_thread(journal.listing,current);stamp=signature(snapshot)
                if stamp!=previous:
                    yield 'event: snapshot\ndata: '+json.dumps(snapshot,ensure_ascii=False,separators=(',',':'))+'\n\n'
                    previous=stamp;sent=time.monotonic()
                elif time.monotonic()-sent>=15:
                    yield ': heartbeat\n\n';sent=time.monotonic()
                await asyncio.sleep(1)
        return StreamingResponse(updates(),media_type='text/event-stream',headers={
            'Cache-Control':'no-store','X-Accel-Buffering':'no','Connection':'keep-alive'})

    @router.get('/{identifier}')
    def detail(identifier:uuid.UUID,user:Annotated[dict,Depends(chat_user)],
               offset:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=500)):
        return journal.detail(user,identifier,offset,limit)

    @router.get('/{identifier}/events')
    def events(identifier:uuid.UUID,user:Annotated[dict,Depends(chat_user)],
               after:int=Query(0,ge=0),limit:int=Query(100,ge=1,le=500)):
        return journal.events(user,identifier,after,limit)

    return router
