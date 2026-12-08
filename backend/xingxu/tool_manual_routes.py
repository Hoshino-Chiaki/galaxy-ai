"""Read-only frontend manual; no business calls and no administrative secrets."""
from typing import Annotated
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse, PlainTextResponse
from galaxy_cli.manual import llms_txt
from .auth import AuthFailure

HEADERS = {'Cache-Control': 'no-store', 'Vary': 'Authorization'}


def create_router(manual, identity):
    router = APIRouter(prefix='/api/v1/galaxy-cli', tags=['Galaxy CLI'])

    def actor(session: Annotated[dict, Depends(identity)]):
        user = session['user']
        if user.get('role') != 'admin':
            raise AuthFailure('forbidden', 'Galaxy CLI 说明书仅管理员可查看。', 403)
        return user

    @router.get('/manual')
    def catalog(user: Annotated[dict, Depends(actor)]):
        return JSONResponse(manual.catalog(user), headers=HEADERS)

    @router.get('/llms.txt')
    def short_index(user: Annotated[dict, Depends(actor)]):
        return PlainTextResponse(llms_txt(manual.rows(user)), headers=HEADERS)

    @router.get('/manual/{name}.md')
    def markdown(name: str, user: Annotated[dict, Depends(actor)]):
        return PlainTextResponse(manual.get(user, name)['markdown'],
                                 media_type='text/markdown', headers=HEADERS)

    @router.get('/manual/{name}')
    def tool(name: str, user: Annotated[dict, Depends(actor)]):
        return JSONResponse(manual.get(user, name), headers=HEADERS)

    return router
