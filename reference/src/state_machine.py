from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .contracts import ExecutionBudget, ExecutionState, PlanAction

TASK_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

VALID_TRANSITIONS: Dict[ExecutionState, Set[ExecutionState]] = {
    ExecutionState.PENDING: {
        ExecutionState.RUNNING,
        ExecutionState.CANCELLED,
        ExecutionState.BUDGET_EXCEEDED,
        ExecutionState.FAILED,
    },
    ExecutionState.RUNNING: {
        ExecutionState.RETRYING,
        ExecutionState.SUCCEEDED,
        ExecutionState.FAILED,
        ExecutionState.BUDGET_EXCEEDED,
        ExecutionState.CANCELLED,
    },
    ExecutionState.RETRYING: {
        ExecutionState.RUNNING,
        ExecutionState.FAILED,
        ExecutionState.BUDGET_EXCEEDED,
    },
    ExecutionState.SUCCEEDED: set(),
    ExecutionState.FAILED: set(),
    ExecutionState.CANCELLED: set(),
    ExecutionState.BUDGET_EXCEEDED: set(),
}


class InvalidStateTransitionError(RuntimeError):
    """Raised when code attempts an illegal workflow state transition."""


class BudgetExceededError(RuntimeError):
    """Raised when step count or token consumption breaches ExecutionBudget."""


class IdempotencyConflictError(ValueError):
    """Raised when an existing (owner, task_id) is reused with a different plan fingerprint."""


def canonical_plan_fingerprint(plan: Sequence[PlanAction]) -> str:
    """Compute a deterministic SHA-256 fingerprint over a normalized plan payload."""
    payload = [{"tool": a.tool, "args": a.args} for a in plan]
    normalized = json.dumps(payload, sort_keys=True, ensure_ascii=False, allow_nan=False)
    if len(normalized) > 16000:
        raise ValueError("serialized plan exceeds 16000 characters")
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


class WorkflowStateMachine:
    """Explicit state machine tracking transitions and enforcing step/token budgets."""

    def __init__(self, budget: ExecutionBudget) -> None:
        budget.validate()
        self.budget = budget
        self.state: ExecutionState = ExecutionState.PENDING
        self.history: List[ExecutionState] = [ExecutionState.PENDING]
        self.steps_executed: int = 0
        self.tokens_used: int = 0

    def transition(self, next_state: ExecutionState) -> None:
        allowed = VALID_TRANSITIONS.get(self.state, set())
        if next_state not in allowed:
            raise InvalidStateTransitionError(
                f"illegal state transition: {self.state.value} -> {next_state.value}"
            )
        self.state = next_state
        self.history.append(next_state)

    def check_and_consume(self, step_tokens: int) -> None:
        if self.steps_executed + 1 > self.budget.max_steps:
            self.transition(ExecutionState.BUDGET_EXCEEDED)
            raise BudgetExceededError(
                f"step budget exceeded: max_steps={self.budget.max_steps}"
            )
        if self.tokens_used + step_tokens > self.budget.max_tokens:
            self.transition(ExecutionState.BUDGET_EXCEEDED)
            raise BudgetExceededError(
                f"token budget exceeded: used={self.tokens_used} + {step_tokens} > {self.budget.max_tokens}"
            )
        self.steps_executed += 1
        self.tokens_used += step_tokens


class IdempotencyStore:
    """SQLite-backed atomic idempotency ledger with cancel tombstones and note side-effects."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.db = sqlite3.connect(db_path, timeout=5.0)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                owner TEXT NOT NULL,
                task_id TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                state TEXT NOT NULL,
                result_json TEXT NOT NULL,
                PRIMARY KEY (owner, task_id)
            );
            CREATE TABLE IF NOT EXISTS notes (
                owner TEXT NOT NULL,
                task_id TEXT NOT NULL,
                step_index INTEGER NOT NULL,
                body TEXT NOT NULL,
                PRIMARY KEY (owner, task_id, step_index)
            );
            """
        )

    @staticmethod
    def validate_identity(owner: str, task_id: str) -> None:
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("trusted owner identity is required")
        if not isinstance(task_id, str) or not TASK_ID_RE.fullmatch(task_id):
            raise ValueError("task_id must match ^[a-zA-Z0-9_-]{1,64}$")

    def lookup(self, owner: str, task_id: str) -> Optional[Tuple[str, str, Dict[str, Any]]]:
        row = self.db.execute(
            "SELECT fingerprint, state, result_json FROM tasks WHERE owner=? AND task_id=?",
            (owner, task_id),
        ).fetchone()
        if row is None:
            return None
        return row[0], row[1], json.loads(row[2])

    def save_result(
        self,
        owner: str,
        task_id: str,
        fingerprint: str,
        state: ExecutionState,
        result_payload: Dict[str, Any],
    ) -> None:
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            existing = self.db.execute(
                "SELECT fingerprint, state FROM tasks WHERE owner=? AND task_id=?",
                (owner, task_id),
            ).fetchone()
            if existing:
                if existing[1] == ExecutionState.CANCELLED.value:
                    return
                if existing[0] != fingerprint:
                    raise IdempotencyConflictError(
                        "idempotency key reused with a different plan"
                    )
                return
            self.db.execute(
                "INSERT INTO tasks(owner, task_id, fingerprint, state, result_json) VALUES (?,?,?,?,?)",
                (
                    owner,
                    task_id,
                    fingerprint,
                    state.value,
                    json.dumps(result_payload, ensure_ascii=False),
                ),
            )

    def cancel(self, owner: str, task_id: str) -> bool:
        """Record a cancellation tombstone if the task has not already finished."""
        self.validate_identity(owner, task_id)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            cur = self.db.execute(
                """
                INSERT INTO tasks(owner, task_id, fingerprint, state, result_json)
                VALUES (?, ?, '', ?, ?)
                ON CONFLICT(owner, task_id) DO NOTHING
                """,
                (
                    owner,
                    task_id,
                    ExecutionState.CANCELLED.value,
                    json.dumps({"state": ExecutionState.CANCELLED.value, "steps": []}),
                ),
            )
            return cur.rowcount == 1

    def record_note(self, owner: str, task_id: str, step_index: int, body: str) -> None:
        with self.db:
            self.db.execute(
                """
                INSERT OR IGNORE INTO notes(owner, task_id, step_index, body)
                VALUES (?, ?, ?, ?)
                """,
                (owner, task_id, step_index, body),
            )

    def note_count(self, owner: str) -> int:
        row = self.db.execute(
            "SELECT COUNT(*) FROM notes WHERE owner=?",
            (owner,),
        ).fetchone()
        return int(row[0])

    def close(self) -> None:
        self.db.close()
