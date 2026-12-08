from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BeforeValidator, Field, StringConstraints, model_validator

from .schemas import Input, Status, Title

Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1500)]
Category = Annotated[str, StringConstraints(strip_whitespace=True, max_length=40),
                     BeforeValidator(lambda value: '' if isinstance(value, str) and value.strip() == '未分类' else value)]
Revision = Annotated[int, Field(ge=1, strict=True)]
def normalize_priority(value):
    if isinstance(value, str) and value.upper() in ('T0', 'T1', 'T2', 'T3'):
        return int(value[1])
    return value


Priority = Annotated[Literal[0, 1, 2, 3], BeforeValidator(normalize_priority)]


class RequestItem(Input):
    title: Title
    description: Note = ''
    priority: Priority = 2
    category: Category = ''


class RequestList(Input):
    recipient_id: UUID
    request_key: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    title: Title
    items: Annotated[list[RequestItem], Field(min_length=1, max_length=15)]


MentionMode = Literal['reply', 'summary', 'progress']


class Message(Input):
    id: UUID
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]
    mention_mode: MentionMode | None = None

    @model_validator(mode='after')
    def check_mention(self):
        if self.mention_mode and (not self.content.startswith('@小挚 ') or not self.content[4:].strip()):
            raise ValueError('An explicit @ mention is required')
        return self


class ReadReceipt(Input):
    sequence_no: Annotated[int, Field(ge=0, strict=True)]


class SummaryItem(Input):
    task_id: UUID
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]
    planned_date: date | None = None


class AgreedTask(Input):
    title: Title
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]
    planned_date: date | None = None
    priority: Priority = 2
    category: Category = ''
    evidence: Annotated[list[Annotated[int, Field(ge=1, strict=True)]], Field(min_length=2, max_length=10)]


class Summary(Input):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3500)]
    items: Annotated[list[SummaryItem], Field(max_length=15)]
    new_items: Annotated[list[AgreedTask], Field(max_length=15)] = Field(default_factory=list)


class Confirmation(Input):
    dates: Annotated[dict[UUID, date | None], Field(min_length=1, max_length=15)]


class ProgressValues(Input):
    status: Status
    percent: Annotated[int, Field(ge=0, le=100, strict=True)] | None = None
    planned_date: date | None = None
    actual_date: date | None = None
    note: Note = ''

    @model_validator(mode='after')
    def valid_date(self):
        if self.percent == 100 and self.status != 'done' or self.status == 'done' and self.percent not in (None, 100):
            raise ValueError('100% corresponds to completed tasks')
        if self.status != 'done' and self.actual_date is not None:
            raise ValueError('Only completed tasks can have an actual date')
        return self


class Progress(ProgressValues):
    revision: Revision


class SuggestedProgress(ProgressValues):
    task_id: UUID


class ProgressSuggestion(Input):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    change: SuggestedProgress | None = None


class PriorityUpdate(Input):
    revision: Revision
    priority: Priority


class TaskEdit(Input):
    revision: Revision
    priority: Priority | None = None
    category: Category | None = None
    title: Title | None = None
    description: Note | None = None

    @model_validator(mode='after')
    def require_change(self):
        if all(value is None for value in (self.priority, self.category, self.title, self.description)):
            raise ValueError('Supply at least one field to edit')
        return self
