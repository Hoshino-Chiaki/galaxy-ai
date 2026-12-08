from typing import Annotated

from fastapi import APIRouter, Depends, Response

from ..auth import AuthFailure
from .schemas import MeituanInput, RefreshInput, VerificationInput


def create_router(service, identity, token):
    router = APIRouter(prefix='/api/v1/admin/meituan')

    def channel_user(value: Annotated[dict, Depends(identity)]):
        user = value['user']
        if 'meituan:configure' not in user['permissions']:
            raise AuthFailure('forbidden', '没有美团闪购渠道权限。', 403)
        return user

    @router.get('')
    def settings(user: Annotated[dict, Depends(channel_user)], bearer: Annotated[str, Depends(token)]):
        return service.summary(user, verification_token=bearer)

    @router.put('')
    async def save(body: MeituanInput, response: Response,
                   user: Annotated[dict, Depends(channel_user)], bearer: Annotated[str, Depends(token)]):
        result = service.save(user, body)
        if body.prepare_login:
            response.status_code = 202
            return await service.start(user, bearer, interactive_verification=body.interactive_verification,
                                       accept_terms=body.accept_terms)
        return result

    @router.post('/refresh', status_code=202)
    async def refresh(body: RefreshInput, user: Annotated[dict, Depends(channel_user)],
                      bearer: Annotated[str, Depends(token)]):
        return await service.start(user, bearer, interactive_verification=body.interactive_verification,
                                   accept_terms=body.accept_terms)

    @router.post('/verification', status_code=202)
    def verification(body: VerificationInput, user: Annotated[dict, Depends(channel_user)],
                     bearer: Annotated[str, Depends(token)]):
        return service.submit_verification(user, body, bearer)

    @router.post('/cancel')
    async def cancel(user: Annotated[dict, Depends(channel_user)]):
        return await service.cancel(user)

    return router
