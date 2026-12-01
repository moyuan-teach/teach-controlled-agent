from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, Optional, Tuple


class ExecutionState(str, Enum):
    """Explicit lifecycle states for a controlled agent workflow run."""

    PENDING = "pending"
    RUNNING = "running"
    RETRYING = "retrying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BUDGET_EXCEEDED = "budget_exceeded"


@dataclass(frozen=True)
class ParamSpec:
    """Typed parameter contract validated before any tool handler executes."""

    name: str
    param_type: str  # "str" | "int" | "float" | "bool"
    required: bool = True
    min_len: Optional[int] = None
    max_len: Optional[int] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    enum: Tuple[Any, ...] = ()
    must_match_owner_prefix: bool = False


@dataclass(frozen=True)
class ToolSpec:
    """Declarative tool contract with schema, permission scopes, and cost metadata."""

    name: str
    description: str
    params: Tuple[ParamSpec, ...]
    allowed_roles: Tuple[str, ...]
    estimated_tokens: int = 120
    idempotent_safe: bool = True
    handler: Optional[Callable[[str, str, Dict[str, Any]], Dict[str, Any]]] = None


@dataclass(frozen=True)
class PlanAction:
    """Single step inside an agent execution plan."""

    tool: str
    args: Dict[str, Any]


@dataclass(frozen=True)
class ExecutionBudget:
    """Hard runtime ceiling preventing runaway loops or unbounded cost."""

    max_steps: int = 5
    max_tokens: int = 1200
    max_retries_per_step: int = 2

    def validate(self) -> None:
        if type(self.max_steps) is not int or not 1 <= self.max_steps <= 20:
            raise ValueError("max_steps must be an integer in 1..20")
        if type(self.max_tokens) is not int or self.max_tokens < 100:
            raise ValueError("max_tokens must be an integer >= 100")
        if type(self.max_retries_per_step) is not int or not 0 <= self.max_retries_per_step <= 5:
            raise ValueError("max_retries_per_step must be an integer in 0..5")


@dataclass(frozen=True)
class StepRecord:
    """Deterministic audit entry for one executed tool step."""

    step_index: int
    tool: str
    args: Dict[str, Any]
    attempts: int
    status: str  # "succeeded" | "fallback" | "failed"
    tokens_used: int
    latency_ms: float
    output: Dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "step_index": self.step_index,
            "tool": self.tool,
            "args": dict(self.args),
            "attempts": self.attempts,
            "status": self.status,
            "tokens_used": self.tokens_used,
            "latency_ms": round(self.latency_ms, 3),
            "output": dict(self.output),
            "error": self.error,
        }


@dataclass(frozen=True)
class RunResult:
    """Top-level result contract returned by ControlledExecutor.run()."""

    owner: str
    role: str
    task_id: str
    state: ExecutionState
    replayed: bool
    fingerprint: str
    total_tokens: int
    steps: Tuple[StepRecord, ...]
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "owner": self.owner,
            "role": self.role,
            "task_id": self.task_id,
            "state": self.state.value,
            "replayed": self.replayed,
            "fingerprint": self.fingerprint,
            "total_tokens": self.total_tokens,
            "steps": [s.to_dict() for s in self.steps],
            "error": self.error,
        }
