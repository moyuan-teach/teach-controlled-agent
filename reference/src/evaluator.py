from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .contracts import ExecutionState, PlanAction, RunResult
from .executor import ControlledExecutor


@dataclass(frozen=True)
class GoldenCase:
    """Declarative evaluation scenario with expected outcome or exception class."""

    case_id: str
    description: str
    owner: str
    role: str
    task_id: str
    plan: Tuple[PlanAction, ...]
    expected_state: Optional[ExecutionState] = None
    expected_exception: Optional[type] = None
    custom_check: Optional[Callable[[RunResult], bool]] = None


def percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return ordered[rank]


class GoldenEvaluator:
    """Runs golden regression scenarios and emits pass-rate & latency telemetry."""

    def __init__(self, executor: ControlledExecutor) -> None:
        self.executor = executor

    def evaluate(self, cases: Sequence[GoldenCase]) -> Dict[str, Any]:
        results: List[Dict[str, Any]] = []
        latencies: List[float] = []
        passed = 0

        for case in cases:
            started = time.perf_counter()
            ok = False
            detail = ""
            try:
                res = self.executor.run(case.owner, case.role, case.task_id, case.plan)
                if case.expected_exception is not None:
                    ok = False
                    detail = f"expected exception {case.expected_exception.__name__}, got {res.state.value}"
                else:
                    state_ok = case.expected_state is None or res.state == case.expected_state
                    custom_ok = case.custom_check is None or case.custom_check(res)
                    ok = state_ok and custom_ok
                    detail = f"state={res.state.value}, replayed={res.replayed}"
            except Exception as exc:
                if case.expected_exception is not None and isinstance(exc, case.expected_exception):
                    ok = True
                    detail = f"caught expected {type(exc).__name__}"
                else:
                    ok = False
                    detail = f"unexpected {type(exc).__name__}: {exc}"

            elapsed_ms = (time.perf_counter() - started) * 1000.0
            latencies.append(elapsed_ms)
            if ok:
                passed += 1
            results.append(
                {
                    "case_id": case.case_id,
                    "description": case.description,
                    "passed": ok,
                    "latency_ms": round(elapsed_ms, 3),
                    "detail": detail,
                }
            )

        total = len(cases)
        return {
            "total_cases": total,
            "passed_cases": passed,
            "failed_cases": total - passed,
            "pass_rate": round((passed / total) if total else 0.0, 4),
            "latency_p50_ms": round(percentile(latencies, 50), 3),
            "latency_p95_ms": round(percentile(latencies, 95), 3),
            "cases": results,
        }
