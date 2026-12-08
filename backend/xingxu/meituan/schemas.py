from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator
import re


class RefreshInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    interactive_verification: StrictBool = True
    accept_terms: StrictBool = False


class MeituanInput(RefreshInput):
    login_method: Literal['password', 'sms'] = 'password'
    account: str = Field(min_length=1, max_length=160)
    password: str = Field(default='', max_length=256)
    prepare_login: StrictBool = True

    @field_validator('account')
    @classmethod
    def account_value(cls, value):
        value = value.strip()
        if not value or any(ord(c) < 32 for c in value):
            raise ValueError('Invalid account')
        return value

    @model_validator(mode='after')
    def sms_phone(self):
        if self.login_method == 'sms' and not re.fullmatch(r'1[0-9]{10}', self.account):
            raise ValueError('SMS login requires an 11-digit mainland mobile number')
        return self


class SendVerification(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    kind: Literal['send']


class CodeVerification(BaseModel):
    model_config = ConfigDict(extra='forbid')
    id: UUID
    kind: Literal['code']
    code: str = Field(pattern=r'^[0-9]{6}$')


VerificationInput = Annotated[SendVerification | CodeVerification, Field(discriminator='kind')]
