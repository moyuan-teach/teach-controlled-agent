# Controlled Agent · 可控工具编排与幂等工作流引擎（教学项目）

> **墨圆大模型（Moyuan Teach）官方公开教学旗舰项目 · Stage 2 · 工具调用、状态机与工作流可靠性**
>
> 在线配套分屏源码工作台与逐行精读教程：[https://cs.playoffer.cn/projects/controlled-agent](https://cs.playoffer.cn/projects/controlled-agent)

打造带强 Schema 校验、RBAC 权限隔离、显式状态机、SQLite 幂等回放与熔断降级的生产级 Agent 执行引擎。本项目零第三方运行时依赖（仅需 Python 3.9+ 与 `pytest`），完全开源供所有 AI 工程师克隆、调试与复现。

## 目录结构

```text
teach-controlled-agent/
├── starter/      # 学员动手实现脚手架（带 TODO 契约与 verify.py）
├── reference/    # 官方参考实现（全部自动化用例 100% 通过）
└── tests/        # 平台同款 pytest 验收测试套件
```

## 快速开始

```bash
# 1. 克隆教学仓库
git clone https://github.com/moyuan-teach/teach-controlled-agent.git
cd teach-controlled-agent

# 2. 先在 reference/ 下运行一次自动化验收，确认环境正常
python3 reference/verify.py

# 3. 切换到 starter/ 按章节完成 TODO 并运行本地验收
cd starter
python3 verify.py
```

---

# Controlled Agent · 项目全景与架构设计

## 1. 业务目标：让带副作用的工具调用真正“可控、可回放、可审计”

当 Agent 从 Stage 1 的“只读知识问答”跨入 Stage 2 的“调用外部工具写数据库、查订单、发起退款、同步 ERP”，工程复杂度会瞬间发生质变。生产环境里 90% 的 Agent 故障不是因为模型不够聪明，而是执行运行时缺少底线护栏：

1. **工具越权与参数污染**：模型听信了用户输入里的诱导，把普通学员的请求转发给了 `refund_order`，或者传入 `order_id="student-b-order-99"` 偷看他人订单，抑或塞入未声明的额外字段触发后端接口异常。
2. **网络超时重试引发重复扣款/重复落库**：第 2 步刚写入备注、响应包却在网关超时，客户端带着同一个 `task_id` 重试，如果没有幂等台账与计划指纹校验，同一张订单就会被重复写入甚至重复退款。
3. **无限重试循环烧光 Token 预算**：下游服务返回 503，Agent 在 `while True` 循环里不停重试工具，既打垮了原本就脆弱的下游（缺少熔断器），又在几分钟内烧穿了成本天花板（缺少步数/Token 预算守卫）。
4. **线上黑盒无法复现与回归**：出了异常只能翻散乱的 print 日志，改了一行权限代码也不知道有没有破坏旧场景（缺少确定性回放日志与黄金集评测门禁）。

**Controlled Agent** 是 Stage 2 的旗舰结课项目。它基于 Python 3.9+ 标准库与 SQLite 构建了一套五层可控执行引擎，把“工具契约、权限隔离、显式状态机、事务幂等、熔断退避与黄金评测”全部落成可单元测试的真实工程代码。

## 2. 系统总体架构

整个执行引擎严格遵循“先幂等查重 -> 再全计划静态预校验 -> 再受预算与熔断约束的逐步执行 -> 最后原子落账与回放留痕”的确定性控制流：

```mermaid
flowchart TD
    REQ[请求: owner, role, task_id, plan] --> FP[计算规范化 SHA-256 计划指纹]
    FP --> IDEM{IdempotencyStore 查询}
    IDEM -->|已取消墓碑| CANCEL[返回 CANCELLED replayed=True]
    IDEM -->|已存在且指纹一致| REPLAY[返回历史 RunResult replayed=True]
    IDEM -->|已存在但指纹不同| CONF[抛出 IdempotencyConflictError]
    IDEM -->|新任务| PRE[全计划预校验: ToolRegistry RBAC + Schema + Owner Scope]
    PRE --> SM[WorkflowStateMachine: PENDING -> RUNNING]
    SM --> BUD{步数 & Token 预算检查}
    BUD -->|超限| BEX[转 BUDGET_EXCEEDED 并落账返回]
    BUD -->|充足| CB{CircuitBreaker 状态}
    CB -->|Open 短路| FB[触发 Fallback 或标记 FAILED]
    CB -->|Closed / Half-Open| EXEC[执行工具 Handler]
    EXEC -->|TransientToolError| RETRY[转 RETRYING + 指数退避重试]
    EXEC -->|成功| NEXT[记录 StepRecord + ReplayLog]
    NEXT --> SAVE[SQLite BEGIN IMMEDIATE 原子落账 -> SUCCEEDED]
```

五个核心代码模块职责分明：
- **`src/contracts.py`**：冻结的强类型数据契约（`ExecutionState`、`ParamSpec`、`ToolSpec`、`ExecutionBudget`、`PlanAction`、`StepRecord`、`RunResult`）。
- **`src/registry.py`**：`ToolRegistry` 管理工具白名单（`allowlist`）、RBAC 角色授权、零容忍参数 Schema 校验（禁止未知字段、拒绝 `bool` 冒充 `int`、校验枚举与上下界）以及 `must_match_owner_prefix` 跨用户访问隔离。
- **`src/state_machine.py`**：`WorkflowStateMachine` 用显式状态转移表 `VALID_TRANSITIONS` 杜绝非法跃迁并强控 `max_steps` / `max_tokens`；`IdempotencyStore` 基于 SQLite `BEGIN IMMEDIATE` 实现原子结果存档、指纹冲突检测与取消墓碑（`cancel`）。
- **`src/executor.py`**：`ControlledExecutor` 整合 `CircuitBreaker`（`closed -> open -> half_open` 三态恢复）、可注入时钟/休眠函数的指数退避重试、按工具注册的降级回调 `fallbacks`，以及 `ReplayLog` 确定性 JSONL 事件流。
- **`src/evaluator.py` & `verify.py`**：`GoldenEvaluator` 批量运行正常、幂等、越权、Schema 拦截等黄金场景，统计 `pass_rate` 与 `latency_p50_ms` / `latency_p95_ms`，`verify.py` 产出平台标准 `verification-report.json`。

## 3. 与 Stage 2 课程模块的对应关系

- **M5 Function Calling 与工具契约** → Chapter 1–2（强类型 `ToolSpec`、Schema 校验与 RBAC/Owner 隔离）。
- **M6 Agent 运行时循环与状态机** → Chapter 3（显式有限状态机 `VALID_TRANSITIONS` 与步数/Token 预算天花板）。
- **M7 工作流幂等、重试与熔断** → Chapter 3–4（SQLite `BEGIN IMMEDIATE` 幂等台账、取消墓碑、指数退避与三态熔断器）。
- **M8 黄金数据集与离线评测** → Chapter 5–6（确定性 JSONL 回放日志、`GoldenEvaluator` 与 `verify.py` 回归门禁）。

## 4. 本地运行与自动化验收指南

```bash
# 1. 运行全部 12 项核心单元测试
python3 -m pytest content/projects/controlled-agent/tests/test_controlled_agent.py -v

# 2. 运行自动验收脚本，产出 verification-report.json
python3 content/projects/controlled-agent/reference/verify.py
```

验收通过后将输出 `passed: true, score: 100.0` 的 `verification-report.json`，可直接提交至平台实践审阅流程。
