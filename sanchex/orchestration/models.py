from dataclasses import dataclass
from typing import Literal


OrchestrationMode = Literal["single", "parallel", "chain"]
SubtaskKind = Literal["research", "implementation_analysis", "code_review"]


@dataclass(frozen=True)
class SubtaskSpec:
    task_id: str
    task: str
    kind: str


@dataclass(frozen=True)
class SubtaskResult:
    task_id: str
    kind: str
    status: str
    code: str
    output: str
    retryable: bool = False
    cause_task_id: str | None = None
    cause_code: str | None = None


@dataclass(frozen=True)
class OrchestrationResult:
    mode: str
    status: str
    code: str
    results: tuple[SubtaskResult, ...] = ()
    message: str = ""
