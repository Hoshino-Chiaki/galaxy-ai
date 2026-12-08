"""Frontend-ready settings APIs. No secret is ever returned."""
from typing import Annotated

from fastapi import APIRouter, Depends, Response, Query
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from galaxy_cli.registry import ToolError

from ..auth import AuthFailure


class ApplicationInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    client_key: str = Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')
    client_secret: SecretStr | None = Field(default=None, max_length=256)
    default_account_id: str = Field(pattern=r'^[0-9]{1,32}$')


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: str = Field(default='default', pattern=r'^(default|custom)$')
    account_ids: list[Annotated[str, Field(pattern=r'^[0-9]{1,32}$')]] = Field(min_length=1, max_length=100)
    default_account_id: str | None = Field(default=None, pattern=r'^[0-9]{1,32}$')
    client_key: str | None = Field(default=None, min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')
    client_secret: SecretStr | None = Field(default=None, max_length=256)


class PoolInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1,max_length=80)
    client_key: str = Field(min_length=1,max_length=128,pattern=r'^[A-Za-z0-9_-]+$')
    client_secret: SecretStr | None = Field(default=None,min_length=1,max_length=256)
    account_ids: list[Annotated[str,Field(pattern=r'^[0-9]{1,32}$')]] = Field(min_length=1,max_length=100)
    default_account_id: str | None = Field(default=None,pattern=r'^[0-9]{1,32}$')
    enabled: bool = True
    revision: str | None = Field(default=None,pattern=r'^[0-9a-f]{32}$')


def values(body):
    result = body.model_dump(exclude_none=True)
    if body.client_secret is not None:
        result['client_secret'] = body.client_secret.get_secret_value()
    return result


def create_router(service, auth, identity):
    router = APIRouter(prefix='/api/v1/douyin', tags=['douyin'])

    def owner(value: Annotated[dict, Depends(identity)], response: Response):
        user = value['user']
        if not any(p.startswith('douyin:') for p in user['permissions']):
            raise AuthFailure('forbidden', '没有抖音渠道权限。', 403)
        response.headers['Cache-Control'] = 'no-store'
        return user

    @router.get('/pool')
    def pool(user: Annotated[dict,Depends(owner)]):
        return service.pool.list(user,manager=True)

    @router.post('/pool')
    def pool_create(body: PoolInput,user: Annotated[dict,Depends(owner)]):
        return service.pool.save(user,values(body))

    @router.put('/pool/{identifier}')
    def pool_update(identifier: str,body: PoolInput,user: Annotated[dict,Depends(owner)]):
        return service.pool.save(user,values(body),identifier)

    @router.delete('/pool/{identifier}')
    def pool_delete(identifier: str,revision: Annotated[str,Query(pattern=r'^[0-9a-f]{32}$')],user: Annotated[dict,Depends(owner)]):
        return service.pool.delete(user,identifier,revision)

    @router.post('/pool/{identifier}/check')
    def pool_check(identifier: str,user: Annotated[dict,Depends(owner)]):
        try:return service.check(user,identifier)
        except ToolError as error:raise AuthFailure(error.code,error.message,502) from None

    @router.get('/connections')
    def connections(user: Annotated[dict,Depends(owner)]):
        return service.pool.list(user)

    @router.get('/application')
    def application(user: Annotated[dict, Depends(owner)]):
        return service.application(user)

    @router.put('/application')
    def save_application(body: ApplicationInput, user: Annotated[dict, Depends(owner)]):
        return service.save_application(user, values(body))

    @router.get('/connection')
    def connection(user: Annotated[dict, Depends(owner)]):
        return service.summary(user)

    @router.put('/connection')
    def save_connection(body: ConnectionInput, user: Annotated[dict, Depends(owner)]):
        return service.save_connection(user, user, values(body))

    @router.delete('/connection')
    def disconnect(user: Annotated[dict, Depends(owner)]):
        return service.disconnect(user)

    @router.post('/connection/check')
    def check(user: Annotated[dict, Depends(owner)]):
        try:
            return service.check(user)
        except ToolError as error:
            raise AuthFailure(error.code, error.message, 502) from None

    @router.put('/bindings/{user_id}')
    def bind(user_id: str, body: ConnectionInput, user: Annotated[dict, Depends(owner)]):
        service._require(user, 'douyin:app:configure')
        with auth.repository.transaction(write=False) as state:
            target = state['users'].get(user_id)
            if not target or target['workspace_id'] != user['workspace_id'] or not target.get('active'):
                raise AuthFailure('not_found', '同企业下没有该有效账号。', 404)
            target = auth._public(target)
        return service.save_connection(user, target, values(body))

    return router
