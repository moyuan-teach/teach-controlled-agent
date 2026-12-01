# Controlled Agent · 可控工具编排与幂等工作流引擎（教学项目）

> **墨圆大模型（Moyuan Teach）官方公开教学旗舰项目 · Stage 2 · 工具调用、状态机与工作流可靠性**
>
> 在线配套分屏源码工作台与逐行精读教程：[https://cs.playoffer.cn/projects/controlled-agent](https://cs.playoffer.cn/projects/controlled-agent)

## 目录结构

```text
teach-controlled-agent/
├── starter/      # 学员动手实现脚手架（带 TODO 契约与 verify.py）
├── reference/    # 官方参考实现（全部自动化用例 100% 通过）
└── tests/        # 平台同款 pytest 验收测试套件
```

---

# Controlled Agent · 项目全景与架构设计

## 1. 业务目标与真实生产痛点

当 Agent 从 Stage 1 的“只读知识问答”跨入 Stage 2 的“调用工具查订单、写备注、发起退款、同步外部 ERP”，故障后果会从“答错一句话”升级为“**写坏真实业务账本**”。线上 90% 的 Agent 生产事故并非模型不够聪明，而是运行时缺少确定性底线护栏：

1. **垂直越权、水平越权与参数污染**：普通 `student` 被诱导调起管理员工具 `refund_order`；或角色合法却把 `order_id` 填成别人的 `"student-b-order-99"` 偷看他人订单（IDOR）；抑或塞入未知字段 `"extra"`、用 `bool` 冒充 `int` 打穿下游接口。
2. **超时重试重复落库与取消复活**：第 2 步写入备注后网关超时，客户端带同 `task_id` 重试引发重复写入；或复用旧 `task_id` 偷换执行计划；或用户已取消任务，迟到的重试消息又将其重新执行。
3. **盲目重试风暴与失控成本**：下游返回 503 时零间隔狂重试打垮下游，几分钟烧穿 Token/步数预算，且单个边缘同步工具故障拖垮整个主流程。
4. **线上黑盒无法复盘与回归**：缺乏确定性回放日志，改一行鉴权逻辑也不知是否破坏了拦截防线，只看平均延迟被长尾重试蒙蔽。

**Controlled Agent** 是 Stage 2（工具调用、状态机与工作流可靠性）的旗舰结课项目。它基于 Python 3.9+ 标准库与 SQLite 构建五层可控执行体系（内置 `src/llm_adapter.py` 双模适配器，默认零依赖确定性运行，按需切入 OpenAI 兼容实时模型），把大厂 Agent 运行时最核心的容错与治理能力落成可单元测试的工程代码。

## 2. 系统总体架构与控制流

引擎严格遵循**“幂等与取消墓碑拦截 -> 全计划静态预校验 -> 预算与熔断受控执行 -> SQLite 原子落账与 JSONL 回放”**的确定性控制流：

```mermaid
flowchart TD
    REQ["请求 (owner + role + task_id + plan)"] --> FP["canonical_plan_fingerprint (规范化SHA-256)"]
    FP --> IDEM{"IdempotencyStore 查询"}
    IDEM -->|"已取消墓碑"| CAN["返回 CANCELLED (replayed=True)"]
    IDEM -->|"同指纹命中"| REP["返回历史 RunResult (replayed=True)"]
    IDEM -->|"指纹冲突"| CNF["抛出 IdempotencyConflictError"]
    IDEM -->|"新任务"| PRE["全计划静态预校验: Allowlist + RBAC + 严格Schema + Owner前缀"]
    PRE --> SM["WorkflowStateMachine (PENDING -> RUNNING)"]
    SM --> BUD{"事前步数/Token 预算检查"}
    BUD -->|"超限"| BEX["转 BUDGET_EXCEEDED -> 落账返回"]
    BUD -->|"充足"| CB{"每工具 CircuitBreaker 状态"}
    CB -->|"Open 短路"| FB["执行 Fallback 降级或 FAILED"]
    CB -->|"Closed / Half-Open"| EX["调用工具 handler"]
    EX -->|"TransientToolError"| RT["转 RETRYING -> 指数退避重试"]
    RT --> EX
    EX -->|"成功 / 降级"| SAVE["记 StepRecord + ReplayLog -> BEGIN IMMEDIATE 落账"]
```

五个核心模块职责正交：
- **`src/contracts.py`**：冻结的 `ExecutionState(str, Enum)`、`ParamSpec`、`ToolSpec`、`PlanAction`、`ExecutionBudget`、`StepRecord`、`RunResult`。
- **`src/registry.py`**：部署 `allowlist`、RBAC 角色矩阵、拒收未知键与 `bool` 冒充 `int` 的零容忍 Schema，以及 `must_match_owner_prefix` 水平越权拦截。
- **`src/state_machine.py`**：`VALID_TRANSITIONS` 显式状态机、事前预算守卫，以及 SQLite `BEGIN IMMEDIATE` 原子幂等台账、指纹冲突检测与取消墓碑。
- **`src/executor.py`**：全计划预校验、可注入虚拟时钟的三态 `CircuitBreaker`、可注入休眠的指数退避、`fallbacks` 降级与单调序号 `ReplayLog` JSONL。
- **`src/evaluator.py` & `verify.py`**：覆盖正向与预期异常拦截的 `GoldenEvaluator`（含 P50/P95 分位延迟）与 Schema 2.0 `verify.py` 门禁。

## 3. 架构设计取舍矩阵（Why This Design）

| 架构决策维度 | 本项目方案（Production-Grade） | 常见朴素方案（Naive Alternative） | 核心取舍与收益 |
| :--- | :--- | :--- | :--- |
| **幂等台账与冲突防护** | **SQLite `BEGIN IMMEDIATE` + `(owner, task_id)` + SHA-256 指纹** | 进程内 `dict` 仅按 `task_id` 缓存 | 防重启丢账、多租户键碰撞与写锁死锁，精准拦截偷换计划的 409 冲突 |
| **计划校验时机** | **全计划静态预校验（执行前零副作用）** | 执行循环内边校验边调用 | 第 3 步越权绝不会让第 1–2 步留下不可逆脏写，快速失败零污染 |
| **重试与熔断策略** | **仅 `TransientToolError` 指数退避 + 每工具三态熔断 + Fallback** | 全异常 `for _ in range(5)` 盲目重试 | 避免对 400/403 无效重试与下游重试风暴，单工具故障不拖垮主链路 |
| **生命周期状态管理** | **显式 FSM (`VALID_TRANSITIONS` + 空出边终态)** | 多布尔标志（`is_done`/`is_cancelled`） | 根治矛盾状态组合与终态误回退，所有状态流转可审计断言 |
| **异步取消防复活** | **取消墓碑（`INSERT ... ON CONFLICT DO NOTHING`）** | 取消时直接 `DELETE` 任务记录 | 根治 Cancel-Before-Run 迟到消息复活，且不篡改已成功历史账本 |

## 4. 三步通关路线图（从读懂到交付简历）

1. **第一步：吃透五层契约与跑通参考基线（2 小时）**：精读 `overview.md` 与 Chapter 1，运行 12 项参考测试，建立可控执行基线。
2. **第二步：逐章攻坚 `starter/` 核心运行时（8–11 小时）**：按 Chapter 2 → 5 依次补全 `registry.py`、`state_machine.py`、`executor.py`、`evaluator.py` 全部 `# TODO(chapter-N)`，每章用 `pytest -k` 即时验收。
3. **第三步：自动验收与生产演进复盘（2–3 小时）**：在 Chapter 6 运行 `verify.py` 产出 `score=100.0` 的 `verification-report.json`，整理 JSONL 回放日志、黄金集 P50/P95 及分布式演进（PostgreSQL / Saga / HITL）写入 README。

## 5. 本地克隆、运行与自动化验收指南

支持从 **GitHub 公开仓库** 或 **Bootcamp Git Gateway** 拉取：

```bash
# 方式 A：GitHub 公开仓库
git clone https://github.com/moyuan-teach/teach-controlled-agent.git && cd teach-controlled-agent

# 方式 B：Bootcamp Git Gateway（学员高速通道）
git clone https://cs.playoffer.cn/git/controlled-agent.git && cd controlled-agent
```

在项目或 Monorepo 根目录运行全量测试与自动验收：

```bash
# 1. 运行全部 12 项核心单元测试
python3 -m pytest content/projects/controlled-agent/tests/test_controlled_agent.py -v

# 2. 生成平台标准 Schema 2.0 verification-report.json
python3 content/projects/controlled-agent/reference/verify.py
```

验收通过（`passed=true, score=100.0`）后即可提交仓库与 `verification-report.json` 至平台工作台。
