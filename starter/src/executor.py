from __future__ import annotations

import time
from typing import Any, Callable, Dict, List, Optional, Sequence

from .contracts import ExecutionBudget, PlanAction, RunResult
from .registry import ToolRegistry
from .state_machine import IdempotencyStore


class TransientToolError(RuntimeError):
    pass


class CircuitOpenError(RuntimeError):
    pass


class CircuitBreaker:
    def __init__(
        self,
        *,
        failure_threshold: int = 2,
        recovery_timeout_sec: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = failure_threshold
        self.recovery_timeout_sec = recovery_timeout_sec
        self._clock = clock

    def state(self, tool_name: str) -> str:
        # TODO(chapter-4): 返回 "closed" | "open" | "half_open"。
        raise NotImplementedError("Implement CircuitBreaker.state in Chapter 4")

    def allow(self, tool_name: str) -> bool:
        raise NotImplementedError("Implement CircuitBreaker.allow in Chapter 4")

    def record_success(self, tool_name: str) -> None:
        raise NotImplementedError("Implement CircuitBreaker.record_success in Chapter 4")

    def record_failure(self, tool_name: str) -> None:
        raise NotImplementedError("Implement CircuitBreaker.record_failure in Chapter 4")


class ReplayLog:
    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []

    def append(self, event_type: str, **fields: Any) -> None:
        # TODO(chapter-5): 写入递增 seq 与结构化字段。
        raise NotImplementedError("Implement ReplayLog.append in Chapter 5")

    def to_jsonl(self) -> str:
        raise NotImplementedError("Implement ReplayLog.to_jsonl in Chapter 5")


class ControlledExecutor:
    def __init__(
        self,
        registry: ToolRegistry,
        store: IdempotencyStore,
        *,
        budget: Optional[ExecutionBudget] = None,
        circuit_breaker: Optional[CircuitBreaker] = None,
        fallbacks: Optional[Dict[str, Callable[[str, Dict[str, Any], Exception], Dict[str, Any]]]] = None,
        sleep_fn: Callable[[float], None] = lambda _sec: None,
        base_backoff_sec: float = 0.05,
    ) -> None:
        self.registry = registry
        self.store = store
        self.budget = budget or ExecutionBudget()
        self.breaker = circuit_breaker or CircuitBreaker()
        self.fallbacks = fallbacks or {}
        self.sleep_fn = sleep_fn
        self.base_backoff_sec = base_backoff_sec
        self.replay_log = ReplayLog()

    def run(
        self,
        owner: str,
        role: str,
        task_id: str,
        plan: Sequence[PlanAction],
    ) -> RunResult:
        # TODO(chapter-4):
        # 1. 幂等查询与取消墓碑拦截；
        # 2. 产生任何副作用前完成全部动作的权限与 Schema 预校验；
        # 3. 执行预算扣减、瞬时错误指数退避重试、熔断器短路与降级策略；
        # 4. 持久化最终状态并写入 ReplayLog。
        raise NotImplementedError("Implement ControlledExecutor.run in Chapter 4")
