from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

from .contracts import (
    ExecutionBudget,
    ExecutionState,
    PlanAction,
    RunResult,
    StepRecord,
)
from .registry import ToolRegistry
from .state_machine import (
    BudgetExceededError,
    IdempotencyConflictError,
    IdempotencyStore,
    WorkflowStateMachine,
    canonical_plan_fingerprint,
)


class TransientToolError(RuntimeError):
    """Recoverable error (e.g. upstream 503/timeout) eligible for bounded retry."""


class CircuitOpenError(RuntimeError):
    """Raised when a tool's circuit breaker is open due to consecutive failures."""


class CircuitBreaker:
    """Per-tool circuit breaker supporting closed -> open -> half-open recovery."""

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
        self._failures: Dict[str, int] = {}
        self._opened_at: Dict[str, float] = {}

    def state(self, tool_name: str) -> str:
        opened = self._opened_at.get(tool_name)
        if opened is None:
            return "closed"
        if self._clock() - opened >= self.recovery_timeout_sec:
            return "half_open"
        return "open"

    def allow(self, tool_name: str) -> bool:
        return self.state(tool_name) in ("closed", "half_open")

    def record_success(self, tool_name: str) -> None:
        self._failures[tool_name] = 0
        self._opened_at.pop(tool_name, None)

    def record_failure(self, tool_name: str) -> None:
        count = self._failures.get(tool_name, 0) + 1
        self._failures[tool_name] = count
        if count >= self.failure_threshold:
            self._opened_at[tool_name] = self._clock()


class ReplayLog:
    """In-memory deterministic event journal serializable to JSONL for offline replay."""

    def __init__(self) -> None:
        self.events: List[Dict[str, Any]] = []

    def append(self, event_type: str, **fields: Any) -> None:
        self.events.append({"seq": len(self.events) + 1, "event": event_type, **fields})

    def to_jsonl(self) -> str:
        return "\n".join(json.dumps(e, sort_keys=True, ensure_ascii=False) for e in self.events)


class ControlledExecutor:
    """Orchestrates validated, idempotent, budget-guarded, retryable tool workflows."""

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
        self.budget.validate()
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
        self.store.validate_identity(owner, task_id)
        if not isinstance(role, str) or not role.strip():
            raise ValueError("caller role is required")
        if not plan:
            raise ValueError("plan must contain at least one action")

        fingerprint = canonical_plan_fingerprint(plan)
        previous = self.store.lookup(owner, task_id)
        if previous is not None:
            prev_fp, prev_state, prev_payload = previous
            if prev_state == ExecutionState.CANCELLED.value:
                self.replay_log.append("task_cancelled_replay", owner=owner, task_id=task_id)
                return RunResult(
                    owner=owner,
                    role=role,
                    task_id=task_id,
                    state=ExecutionState.CANCELLED,
                    replayed=True,
                    fingerprint=prev_fp,
                    total_tokens=0,
                    steps=(),
                )
            if prev_fp != fingerprint:
                raise IdempotencyConflictError(
                    f"task_id {task_id!r} already exists with a different plan fingerprint"
                )
            self.replay_log.append("task_idempotent_replay", owner=owner, task_id=task_id)
            replayed_steps = tuple(
                StepRecord(**step_dict) for step_dict in prev_payload.get("steps", [])
            )
            return RunResult(
                owner=owner,
                role=role,
                task_id=task_id,
                state=ExecutionState(prev_state),
                replayed=True,
                fingerprint=prev_fp,
                total_tokens=int(prev_payload.get("total_tokens", 0)),
                steps=replayed_steps,
                error=prev_payload.get("error", ""),
            )

        sm = WorkflowStateMachine(self.budget)
        sm.transition(ExecutionState.RUNNING)
        self.replay_log.append("run_started", owner=owner, role=role, task_id=task_id, fingerprint=fingerprint)

        # Pre-validate authorization and schemas for every action BEFORE any side effects.
        validated_plan = []
        for action in plan:
            spec = self.registry.get_authorized_spec(action.tool, role)
            cleaned_args = self.registry.validate_args(spec, owner, action.args)
            validated_plan.append((spec, cleaned_args))

        step_records: List[StepRecord] = []
        for idx, (spec, cleaned_args) in enumerate(validated_plan):
            try:
                sm.check_and_consume(spec.estimated_tokens)
            except BudgetExceededError as exc:
                self.replay_log.append("budget_exceeded", task_id=task_id, step=idx, error=str(exc))
                result = RunResult(
                    owner=owner,
                    role=role,
                    task_id=task_id,
                    state=ExecutionState.BUDGET_EXCEEDED,
                    replayed=False,
                    fingerprint=fingerprint,
                    total_tokens=sm.tokens_used,
                    steps=tuple(step_records),
                    error=str(exc),
                )
                self.store.save_result(owner, task_id, fingerprint, result.state, result.to_dict())
                return result

            step_rec = self._execute_single_step(sm, owner, task_id, idx, spec, cleaned_args)
            step_records.append(step_rec)
            if step_rec.status == "failed":
                sm.transition(ExecutionState.FAILED)
                result = RunResult(
                    owner=owner,
                    role=role,
                    task_id=task_id,
                    state=ExecutionState.FAILED,
                    replayed=False,
                    fingerprint=fingerprint,
                    total_tokens=sm.tokens_used,
                    steps=tuple(step_records),
                    error=step_rec.error,
                )
                self.store.save_result(owner, task_id, fingerprint, result.state, result.to_dict())
                return result

        sm.transition(ExecutionState.SUCCEEDED)
        result = RunResult(
            owner=owner,
            role=role,
            task_id=task_id,
            state=ExecutionState.SUCCEEDED,
            replayed=False,
            fingerprint=fingerprint,
            total_tokens=sm.tokens_used,
            steps=tuple(step_records),
        )
        self.store.save_result(owner, task_id, fingerprint, result.state, result.to_dict())
        self.replay_log.append("run_succeeded", task_id=task_id, total_tokens=sm.tokens_used)
        return result

    def _execute_single_step(
        self,
        sm: WorkflowStateMachine,
        owner: str,
        task_id: str,
        idx: int,
        spec: Any,
        cleaned_args: Dict[str, Any],
    ) -> StepRecord:
        started = time.perf_counter()
        if not self.breaker.allow(spec.name):
            err = CircuitOpenError(f"circuit breaker open for tool {spec.name!r}")
            return self._try_fallback_or_fail(owner, task_id, idx, spec, cleaned_args, 0, started, err)

        max_attempts = 1 + self.budget.max_retries_per_step
        last_error: Optional[Exception] = None
        for attempt in range(1, max_attempts + 1):
            try:
                assert spec.handler is not None
                output = spec.handler(owner, task_id, cleaned_args)
                self.breaker.record_success(spec.name)
                latency_ms = (time.perf_counter() - started) * 1000.0
                self.replay_log.append(
                    "step_succeeded",
                    task_id=task_id,
                    step=idx,
                    tool=spec.name,
                    attempt=attempt,
                )
                return StepRecord(
                    step_index=idx,
                    tool=spec.name,
                    args=cleaned_args,
                    attempts=attempt,
                    status="succeeded",
                    tokens_used=spec.estimated_tokens,
                    latency_ms=latency_ms,
                    output=output,
                )
            except TransientToolError as exc:
                last_error = exc
                self.breaker.record_failure(spec.name)
                self.replay_log.append(
                    "step_transient_error",
                    task_id=task_id,
                    step=idx,
                    tool=spec.name,
                    attempt=attempt,
                    error=str(exc),
                )
                if attempt < max_attempts and self.breaker.allow(spec.name):
                    sm.transition(ExecutionState.RETRYING)
                    self.sleep_fn(self.base_backoff_sec * (2 ** (attempt - 1)))
                    sm.transition(ExecutionState.RUNNING)
                    continue
                break
            except Exception as exc:
                last_error = exc
                self.breaker.record_failure(spec.name)
                break

        assert last_error is not None
        return self._try_fallback_or_fail(
            owner,
            task_id,
            idx,
            spec,
            cleaned_args,
            attempt if "attempt" in locals() else 1,
            started,
            last_error,
        )

    def _try_fallback_or_fail(
        self,
        owner: str,
        task_id: str,
        idx: int,
        spec: Any,
        cleaned_args: Dict[str, Any],
        attempts: int,
        started: float,
        err: Exception,
    ) -> StepRecord:
        latency_ms = (time.perf_counter() - started) * 1000.0
        fb = self.fallbacks.get(spec.name)
        if fb is not None:
            fb_output = fb(owner, cleaned_args, err)
            self.replay_log.append("step_fallback", task_id=task_id, step=idx, tool=spec.name)
            return StepRecord(
                step_index=idx,
                tool=spec.name,
                args=cleaned_args,
                attempts=attempts,
                status="fallback",
                tokens_used=spec.estimated_tokens,
                latency_ms=latency_ms,
                output=fb_output,
                error=str(err),
            )
        self.replay_log.append("step_failed", task_id=task_id, step=idx, tool=spec.name, error=str(err))
        return StepRecord(
            step_index=idx,
            tool=spec.name,
            args=cleaned_args,
            attempts=attempts,
            status="failed",
            tokens_used=spec.estimated_tokens,
            latency_ms=latency_ms,
            error=str(err),
        )
