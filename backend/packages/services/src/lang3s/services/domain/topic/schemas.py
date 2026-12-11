from enum import StrEnum
from typing import Any

from pydantic import BaseModel


class TaskMethod(StrEnum):
    ADD = "add"
    FINALIZE = "finalize"
    RESET = "reset"


class Task(BaseModel):
    method: TaskMethod
    id: str
    data: Any
