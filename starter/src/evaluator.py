from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from .contracts import ExecutionState, PlanAction, RunResult
from .executor import ControlledExecutor


@dataclass(frozen=True)
class GoldenCase:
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
    # TODO(chapter-5): 计算给定序列的第 pct 百分位数。
    raise NotImplementedError("Implement percentile in Chapter 5")


class GoldenEvaluator:
    def __init__(self, executor: ControlledExecutor) -> None:
        self.executor = executor

    def evaluate(self, cases: Sequence[GoldenCase]) -> Dict[str, Any]:
        # TODO(chapter-5): 逐条执行黄金测试集，统计 pass_rate 与 latency_p50_ms / latency_p95_ms。
        raise NotImplementedError("Implement GoldenEvaluator.evaluate in Chapter 5")
