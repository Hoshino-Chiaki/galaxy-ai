from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, StrictBool

from .auth import AuthFailure
from .file_storage_routes import UploadInput


class SkillUploadInput(UploadInput):
    scope: Literal['personal', 'shared'] = 'personal'


class EnabledInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: StrictBool


def create_router(skills, identity, token):
    router = APIRouter(prefix='/api/v1/skills')

    def user(value: Annotated[dict, Depends(identity)]):
        skills.permission(value['user'])
        return value['user']

    @router.get('')
    def listing(actor: Annotated[dict, Depends(user)], scope: Literal['all', 'personal', 'shared'] = 'all'):
        return skills.list(actor, scope)

    @router.post('/uploads')
    def reserve(body: SkillUploadInput, actor: Annotated[dict, Depends(user)]):
        return skills.reserve(actor, body.filename, body.size, scope=body.scope)

    @router.put('/uploads/{identifier}/content')
    async def receive(identifier: UUID, request: Request, actor: Annotated[dict, Depends(user)],
                      bearer: Annotated[str, Depends(token)]):
        length = request.headers.get('content-length', '')
        if not length.isdigit(): raise AuthFailure('file_size', '上传必须声明文件大小。', 411)
        if request.headers.get('content-type', '').split(';')[0] != 'application/octet-stream':
            raise AuthFailure('invalid_input', '上传须使用文件数据流。', 415)
        return await skills.receive(actor, identifier, int(length), request.stream(),
                                    lambda: skills.reauthorize(bearer))

    @router.delete('/uploads/{identifier}')
    def cancel(identifier: UUID, actor: Annotated[dict, Depends(user)]):
        skills.release(actor, str(identifier))
        return {'ok': True}

    @router.get('/{identifier}')
    def detail(identifier: UUID, actor: Annotated[dict, Depends(user)]):
        return skills.detail(actor, identifier)

    @router.patch('/{identifier}')
    def toggle(identifier: UUID, body: EnabledInput, actor: Annotated[dict, Depends(user)]):
        return skills.toggle(actor, identifier, body.enabled)

    @router.delete('/{identifier}')
    def delete(identifier: UUID, actor: Annotated[dict, Depends(user)]):
        return skills.delete(actor, identifier)

    @router.get('/{identifier}/files/{path:path}')
    def resource(identifier: UUID, path: str, actor: Annotated[dict, Depends(user)]):
        file, metadata, data = skills.resource(actor, identifier, path)
        headers = {'Content-Disposition': FileResponse(file, filename=file.name).headers['content-disposition']}
        return Response(data, media_type=metadata['media_type'], headers=headers)

    return router
