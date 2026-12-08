from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Status = Literal['pending', 'in_progress', 'done', 'frozen']
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=6000)]


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Requirement(Input):
    title: Title
    description: Description = ''
    priority: Literal[0, 1, 2, 3] = 2
    status: Status = 'pending'


class RequirementUpdate(Requirement):
    revision: Annotated[int, Field(ge=1, strict=True)]


class Move(Input):
    direction: Literal['up', 'down']
    revision: Annotated[int, Field(ge=1, strict=True)]


class Milestone(Input):
    title: Title
    description: Description = ''
    status: Status = 'pending'
    owner: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ''
    planned_date: date
    actual_date: date | None = None
    requirement_id: UUID | None = None

    @model_validator(mode='after')
    def check_actual_date(self):
        if self.status == 'done' and self.actual_date is None:
            raise ValueError('已完成的节点需要实际日期')
        if self.status != 'done' and self.actual_date is not None:
            raise ValueError('实际日期用于已完成的节点')
        return self


class MilestoneUpdate(Milestone):
    revision: Annotated[int, Field(ge=1, strict=True)]


class Comment(Input):
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]
