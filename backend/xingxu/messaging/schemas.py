import uuid
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Audience(Input):
    mode: Literal['all', 'departments', 'users']
    department_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    user_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)

    @model_validator(mode='after')
    def correct_scope(self):
        if (self.mode == 'all' and (self.department_ids or self.user_ids)
                or self.mode == 'departments' and (not self.department_ids or self.user_ids)
                or self.mode == 'users' and (not self.user_ids or self.department_ids)):
            raise ValueError('Audience mode must match its IDs')
        if len(set(self.department_ids)) != len(self.department_ids) or len(set(self.user_ids)) != len(self.user_ids):
            raise ValueError('Duplicate audience ID')
        return self


class Content(Input):
    content: str = Field(min_length=1, max_length=20000)

    @field_validator('content')
    @classmethod
    def nonempty_content(cls, value):
        if not value.strip() or any(ord(c) < 32 and c not in '\r\n\t' for c in value):
            raise ValueError('Invalid message content')
        return value


class NoticeContent(Content):
    title: str = Field(min_length=1, max_length=160)

    @field_validator('title')
    @classmethod
    def nonempty_title(cls, value):
        value = value.strip()
        if not value or any(ord(c) < 32 for c in value):
            raise ValueError('Invalid announcement title')
        return value


class NoticeInput(NoticeContent):
    request_id: uuid.UUID
    audience: Audience


class NoticeUpdate(NoticeContent):
    revision: int = Field(ge=1)


class PrivateInput(Content):
    request_id: uuid.UUID
    recipient_user_id: uuid.UUID


class ReadInput(Input):
    revision: int = Field(ge=1)
