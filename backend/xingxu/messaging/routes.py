import uuid
from typing import Literal
from fastapi import APIRouter, Depends, Query
from .schemas import NoticeInput, NoticeUpdate, PrivateInput, ReadInput
from .service import MessageService


def create_router(identity):
    router = APIRouter(prefix='/api/v1/messages', tags=['messages'])
    service = MessageService()

    def actor(session=Depends(identity)):
        return session['user']

    @router.get('/summary')
    def summary(user=Depends(actor)):
        return service.summary(user)

    @router.get('/targets')
    def targets(kind: Literal['notice', 'private'], user=Depends(actor), q: str = Query('', max_length=160),
                department_id: uuid.UUID | None = None, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100)):
        return service.targets(user, kind, q, department_id, page, page_size)

    @router.get('/departments')
    def departments(user=Depends(actor)):
        return service.departments(user)

    @router.get('/{kind}')
    def listing(kind: Literal['notice', 'private'], user=Depends(actor), box: Literal['inbox', 'sent'] = 'inbox',
                unread: bool = False, page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=100)):
        return service.listing(user, kind, box, unread, page, page_size)

    @router.post('/notice')
    def notice(body: NoticeInput, user=Depends(actor)):
        return service.send(user, 'notice', body)

    @router.post('/private')
    def private(body: PrivateInput, user=Depends(actor)):
        return service.send(user, 'private', body)

    @router.get('/{kind}/{identifier}')
    def detail(kind: Literal['notice', 'private'], identifier: uuid.UUID, user=Depends(actor)):
        return service.detail(user, kind, identifier)

    @router.post('/{kind}/{identifier}/read')
    def read(kind: Literal['notice', 'private'], identifier: uuid.UUID, body: ReadInput, user=Depends(actor)):
        return service.mark_read(user, kind, identifier, body.revision)

    @router.put('/notice/{identifier}')
    def update(identifier: uuid.UUID, body: NoticeUpdate, user=Depends(actor)):
        return service.change_notice(user, identifier, body.revision, body)

    @router.delete('/notice/{identifier}')
    def delete(identifier: uuid.UUID, revision: int = Query(ge=1), user=Depends(actor)):
        return service.change_notice(user, identifier, revision)

    return router
