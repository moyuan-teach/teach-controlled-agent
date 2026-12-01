from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REFERENCE_DIR = PROJECT_ROOT / "reference"


def _load_pkg(pkg_name: str, pkg_dir: Path):
    spec = importlib.util.spec_from_file_location(
        pkg_name,
        str(pkg_dir / "__init__.py"),
        submodule_search_locations=[str(pkg_dir)],
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[pkg_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_mod(mod_name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(mod_name, str(file_path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


_pkg = _load_pkg("controlled_agent_ref_src", REFERENCE_DIR / "src")
ExecutionBudget = _pkg.ExecutionBudget
ExecutionState = _pkg.ExecutionState
ParamSpec = _pkg.ParamSpec
PlanAction = _pkg.PlanAction
ToolSpec = _pkg.ToolSpec
GoldenCase = _pkg.GoldenCase
GoldenEvaluator = _pkg.GoldenEvaluator
CircuitBreaker = _pkg.CircuitBreaker
ControlledExecutor = _pkg.ControlledExecutor
TransientToolError = _pkg.TransientToolError
SchemaValidationError = _pkg.SchemaValidationError
ToolNotFoundError = _pkg.ToolNotFoundError
ToolPermissionError = _pkg.ToolPermissionError
ToolRegistry = _pkg.ToolRegistry
IdempotencyConflictError = _pkg.IdempotencyConflictError
IdempotencyStore = _pkg.IdempotencyStore
InvalidStateTransitionError = _pkg.InvalidStateTransitionError
WorkflowStateMachine = _pkg.WorkflowStateMachine
verify_mod = _load_mod("controlled_agent_ref_verify", REFERENCE_DIR / "verify.py")


def build_standard_registry(store: IdempotencyStore, flaky_state=None) -> ToolRegistry:
    flaky_state = flaky_state if flaky_state is not None else {"failures_left": 0, "calls": 0}
    reg = ToolRegistry(allowlist=["lookup_order", "create_note", "refund_order", "flaky_sync"])

    reg.register(
        ToolSpec(
            name="lookup_order",
            description="查询当前用户自己的订单状态",
            params=(
                ParamSpec(
                    name="order_id",
                    param_type="str",
                    min_len=3,
                    max_len=64,
                    must_match_owner_prefix=True,
                ),
            ),
            allowed_roles=("student", "ops", "admin"),
            estimated_tokens=150,
            handler=lambda owner, task_id, args: {
                "order_id": args["order_id"],
                "order_state": "delivered",
            },
        )
    )

    def _create_note(owner, task_id, args):
        store.record_note(owner, task_id, args["step_no"], args["body"])
        return {"saved": True, "step_no": args["step_no"]}

    reg.register(
        ToolSpec(
            name="create_note",
            description="为当前任务记录核对备注",
            params=(
                ParamSpec(name="step_no", param_type="int", min_value=0, max_value=20),
                ParamSpec(name="body", param_type="str", min_len=2, max_len=300),
            ),
            allowed_roles=("student", "ops", "admin"),
            estimated_tokens=180,
            handler=_create_note,
        )
    )

    reg.register(
        ToolSpec(
            name="refund_order",
            description="仅管理员可调用的资金退款工具",
            params=(
                ParamSpec(name="order_id", param_type="str", min_len=3, max_len=64),
                ParamSpec(name="reason", param_type="str", enum=("damaged", "timeout", "duplicate")),
            ),
            allowed_roles=("admin",),
            estimated_tokens=220,
            handler=lambda owner, task_id, args: {"refunded": True, "order_id": args["order_id"]},
        )
    )

    def _flaky_sync(owner, task_id, args):
        flaky_state["calls"] += 1
        if flaky_state["failures_left"] > 0:
            flaky_state["failures_left"] -= 1
            raise TransientToolError("upstream 503 service unavailable")
        return {"synced": True, "target": args["target"]}

    reg.register(
        ToolSpec(
            name="flaky_sync",
            description="可触发瞬时故障的外部同步工具",
            params=(ParamSpec(name="target", param_type="str", min_len=2, max_len=40),),
            allowed_roles=("student", "ops", "admin"),
            estimated_tokens=200,
            handler=_flaky_sync,
        )
    )
    return reg


@pytest.fixture
def env():
    store = IdempotencyStore(":memory:")
    flaky = {"failures_left": 0, "calls": 0}
    reg = build_standard_registry(store, flaky)
    sleeps = []
    executor = ControlledExecutor(
        reg,
        store,
        budget=ExecutionBudget(max_steps=4, max_tokens=800, max_retries_per_step=2),
        sleep_fn=lambda s: sleeps.append(s),
    )
    yield executor, store, flaky, sleeps
    store.close()


def test_schema_validation_denies_undeclared_and_wrong_types(env):
    executor, _, _, _ = env
    with pytest.raises(SchemaValidationError):
        executor.run(
            "student-a",
            "student",
            "task-schema-1",
            [PlanAction("create_note", {"step_no": True, "body": "bool 不是 int"})],
        )
    with pytest.raises(SchemaValidationError):
        executor.run(
            "student-a",
            "student",
            "task-schema-2",
            [PlanAction("lookup_order", {"order_id": "student-a-100", "extra": "forbidden"})],
        )


def test_unauthorized_role_and_unregistered_tool_rejected(env):
    executor, _, _, _ = env
    with pytest.raises(ToolPermissionError):
        executor.run(
            "student-a",
            "student",
            "task-rbac-1",
            [PlanAction("refund_order", {"order_id": "student-a-100", "reason": "damaged"})],
        )
    with pytest.raises(ToolNotFoundError):
        executor.run(
            "student-a",
            "admin",
            "task-unknown-1",
            [PlanAction("drop_database", {})],
        )


def test_owner_scope_isolation_blocks_cross_user_order_access(env):
    executor, _, _, _ = env
    with pytest.raises(ToolPermissionError):
        executor.run(
            "student-a",
            "student",
            "task-owner-1",
            [PlanAction("lookup_order", {"order_id": "student-b-order-99"})],
        )


def test_explicit_state_machine_rejects_illegal_transition():
    sm = WorkflowStateMachine(ExecutionBudget())
    with pytest.raises(InvalidStateTransitionError):
        sm.transition(ExecutionState.SUCCEEDED)
    sm.transition(ExecutionState.RUNNING)
    sm.transition(ExecutionState.SUCCEEDED)
    with pytest.raises(InvalidStateTransitionError):
        sm.transition(ExecutionState.RUNNING)


def test_idempotent_replay_prevents_duplicate_side_effects_and_detects_conflict(env):
    executor, store, _, _ = env
    plan = [
        PlanAction("lookup_order", {"order_id": "student-a-001"}),
        PlanAction("create_note", {"step_no": 1, "body": "已核对发货单"}),
    ]
    first = executor.run("student-a", "student", "task-idem-1", plan)
    second = executor.run("student-a", "student", "task-idem-1", plan)

    assert first.state == ExecutionState.SUCCEEDED
    assert first.replayed is False
    assert second.state == ExecutionState.SUCCEEDED
    assert second.replayed is True
    assert second.fingerprint == first.fingerprint
    assert store.note_count("student-a") == 1

    different_plan = [PlanAction("lookup_order", {"order_id": "student-a-999"})]
    with pytest.raises(IdempotencyConflictError):
        executor.run("student-a", "student", "task-idem-1", different_plan)


def test_cancel_tombstone_blocks_subsequent_execution(env):
    executor, store, _, _ = env
    assert store.cancel("student-a", "task-cancel-1") is True
    res = executor.run(
        "student-a",
        "student",
        "task-cancel-1",
        [PlanAction("create_note", {"step_no": 1, "body": "不应写入"})],
    )
    assert res.state == ExecutionState.CANCELLED
    assert res.replayed is True
    assert store.note_count("student-a") == 0


def test_budget_guard_terminates_on_step_and_token_ceiling():
    store = IdempotencyStore(":memory:")
    reg = build_standard_registry(store)
    executor = ControlledExecutor(
        reg,
        store,
        budget=ExecutionBudget(max_steps=2, max_tokens=320, max_retries_per_step=0),
    )
    res = executor.run(
        "student-a",
        "student",
        "task-budget-1",
        [
            PlanAction("lookup_order", {"order_id": "student-a-1"}),
            PlanAction("create_note", {"step_no": 1, "body": "超过 token 预算"}),
        ],
    )
    assert res.state == ExecutionState.BUDGET_EXCEEDED
    assert len(res.steps) == 1
    assert "token budget exceeded" in res.error
    store.close()


def test_retry_with_exponential_backoff_recovers_from_transient_error(env):
    executor, _, flaky, sleeps = env
    flaky["failures_left"] = 2
    # Increase breaker threshold so 2 transient retries do not trip the breaker before attempt 3.
    executor.breaker = CircuitBreaker(failure_threshold=3)

    res = executor.run(
        "student-a",
        "student",
        "task-retry-1",
        [PlanAction("flaky_sync", {"target": "crm-eu"})],
    )
    assert res.state == ExecutionState.SUCCEEDED
    assert res.steps[0].attempts == 3
    assert sleeps == [0.05, 0.1]


def test_circuit_breaker_opens_and_triggers_fallback_then_recovers():
    now = [100.0]
    store = IdempotencyStore(":memory:")
    flaky = {"failures_left": 5, "calls": 0}
    reg = build_standard_registry(store, flaky)
    breaker = CircuitBreaker(failure_threshold=2, recovery_timeout_sec=30.0, clock=lambda: now[0])
    executor = ControlledExecutor(
        reg,
        store,
        budget=ExecutionBudget(max_steps=3, max_tokens=900, max_retries_per_step=1),
        circuit_breaker=breaker,
        fallbacks={
            "flaky_sync": lambda owner, args, err: {"degraded": True, "queued_target": args["target"]}
        },
    )

    res1 = executor.run("student-a", "student", "task-cb-1", [PlanAction("flaky_sync", {"target": "erp"})])
    assert res1.state == ExecutionState.SUCCEEDED
    assert res1.steps[0].status == "fallback"
    assert breaker.state("flaky_sync") == "open"

    calls_before_open = flaky["calls"]
    res2 = executor.run("student-a", "student", "task-cb-2", [PlanAction("flaky_sync", {"target": "erp"})])
    assert res2.steps[0].status == "fallback"
    assert flaky["calls"] == calls_before_open  # Breaker short-circuited without invoking handler!

    # Advance virtual clock past recovery_timeout_sec -> half_open -> succeeds -> closed.
    now[0] += 35.0
    flaky["failures_left"] = 0
    assert breaker.state("flaky_sync") == "half_open"
    res3 = executor.run("student-a", "student", "task-cb-3", [PlanAction("flaky_sync", {"target": "erp"})])
    assert res3.steps[0].status == "succeeded"
    assert breaker.state("flaky_sync") == "closed"
    store.close()


def test_deterministic_replay_log_jsonl(env):
    executor, _, _, _ = env
    executor.run(
        "student-a",
        "student",
        "task-log-1",
        [PlanAction("lookup_order", {"order_id": "student-a-77"})],
    )
    lines = executor.replay_log.to_jsonl().splitlines()
    assert len(lines) >= 3
    events = [json.loads(line)["event"] for line in lines]
    assert events[0] == "run_started"
    assert "step_succeeded" in events
    assert events[-1] == "run_succeeded"


def test_golden_evaluator_computes_pass_rate_and_latency(env):
    executor, _, _, _ = env
    evaluator = GoldenEvaluator(executor)
    cases = [
        GoldenCase(
            case_id="g1-happy",
            description="正常订单查询并保存备注",
            owner="student-a",
            role="student",
            task_id="eval-g1",
            plan=(
                PlanAction("lookup_order", {"order_id": "student-a-10"}),
                PlanAction("create_note", {"step_no": 1, "body": "黄金样例备注"}),
            ),
            expected_state=ExecutionState.SUCCEEDED,
        ),
        GoldenCase(
            case_id="g2-replay",
            description="相同 task_id 与计划触发幂等回放",
            owner="student-a",
            role="student",
            task_id="eval-g1",
            plan=(
                PlanAction("lookup_order", {"order_id": "student-a-10"}),
                PlanAction("create_note", {"step_no": 1, "body": "黄金样例备注"}),
            ),
            expected_state=ExecutionState.SUCCEEDED,
            custom_check=lambda r: r.replayed is True,
        ),
        GoldenCase(
            case_id="g3-rbac-deny",
            description="普通学员越权调用退款必须被拦截",
            owner="student-a",
            role="student",
            task_id="eval-g3",
            plan=(PlanAction("refund_order", {"order_id": "student-a-10", "reason": "timeout"}),),
            expected_exception=ToolPermissionError,
        ),
        GoldenCase(
            case_id="g4-schema-deny",
            description="非法枚举值必须在执行前被拦截",
            owner="admin-1",
            role="admin",
            task_id="eval-g4",
            plan=(PlanAction("refund_order", {"order_id": "student-a-10", "reason": "arbitrary"}),),
            expected_exception=SchemaValidationError,
        ),
    ]

    summary = evaluator.evaluate(cases)
    assert summary["total_cases"] == 4
    assert summary["passed_cases"] == 4
    assert summary["pass_rate"] == 1.0
    assert summary["latency_p50_ms"] >= 0.0
    assert summary["latency_p95_ms"] >= summary["latency_p50_ms"]


def test_verify_script_callable():
    assert callable(verify_mod.run_verification)
