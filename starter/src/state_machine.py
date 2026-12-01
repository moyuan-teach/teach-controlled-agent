from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .contracts import ExecutionBudget, ExecutionState, PlanAction


class InvalidStateTransitionError(RuntimeError):
    pass


class BudgetExceededError(RuntimeError):
    pass


class IdempotencyConflictError(ValueError):
    pass


def canonical_plan_fingerprint(plan: Sequence[PlanAction]) -> str:
    # TODO(chapter-3): 将 plan 规范化序列化为 JSON（sort_keys=True, allow_nan=False）并返回 SHA-256。
    raise NotImplementedError("Implement canonical_plan_fingerprint in Chapter 3")


class WorkflowStateMachine:
    def __init__(self, budget: ExecutionBudget) -> None:
        budget.validate()
        self.budget = budget
        self.state: ExecutionState = ExecutionState.PENDING
        self.history: List[ExecutionState] = [ExecutionState.PENDING]
        self.steps_executed: int = 0
        self.tokens_used: int = 0

    def transition(self, next_state: ExecutionState) -> None:
        # TODO(chapter-3): 仅允许 VALID_TRANSITIONS 中声明的合法状态迁移。
        raise NotImplementedError("Implement WorkflowStateMachine.transition in Chapter 3")

    def check_and_consume(self, step_tokens: int) -> None:
        # TODO(chapter-3): 超过 max_steps 或 max_tokens 时迁移到 BUDGET_EXCEEDED 并抛出 BudgetExceededError。
        raise NotImplementedError("Implement WorkflowStateMachine.check_and_consume in Chapter 3")


class IdempotencyStore:
    def __init__(self, db_path: str = ":memory:") -> None:
        self.db = sqlite3.connect(db_path, timeout=5.0)
        # TODO(chapter-3): 创建 tasks 与 notes 表。

    @staticmethod
    def validate_identity(owner: str, task_id: str) -> None:
        raise NotImplementedError("Implement IdempotencyStore.validate_identity in Chapter 3")

    def lookup(self, owner: str, task_id: str) -> Optional[Tuple[str, str, Dict[str, Any]]]:
        raise NotImplementedError("Implement IdempotencyStore.lookup in Chapter 3")

    def save_result(
        self,
        owner: str,
        task_id: str,
        fingerprint: str,
        state: ExecutionState,
        result_payload: Dict[str, Any],
    ) -> None:
        # TODO(chapter-3): 使用 BEGIN IMMEDIATE 事务原子写入，检测 fingerprint 冲突。
        raise NotImplementedError("Implement IdempotencyStore.save_result in Chapter 3")

    def cancel(self, owner: str, task_id: str) -> bool:
        raise NotImplementedError("Implement IdempotencyStore.cancel in Chapter 3")

    def record_note(self, owner: str, task_id: str, step_index: int, body: str) -> None:
        raise NotImplementedError("Implement IdempotencyStore.record_note in Chapter 3")

    def note_count(self, owner: str) -> int:
        raise NotImplementedError("Implement IdempotencyStore.note_count in Chapter 3")

    def close(self) -> None:
        self.db.close()
