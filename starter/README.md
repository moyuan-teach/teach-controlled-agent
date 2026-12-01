# Controlled Agent · Starter 工程骨架

按章节顺序完成以下模块中的 `# TODO(chapter-N)` 任务，并用 `pytest` 验证你的实现：

1. Chapter 1：阅读 `src/contracts.py`，理解显式状态枚举与不可变契约对象。
2. Chapter 2：完成 `src/registry.py` 中的 Schema 强校验、RBAC 角色白名单与 Owner 资源范围校验。
3. Chapter 3：完成 `src/state_machine.py` 中的合法状态转换矩阵、预算守卫与 SQLite 事务幂等台账。
4. Chapter 4：完成 `src/executor.py` 中的预校验、指数退避重试、每工具熔断器与降级策略。
5. Chapter 5：完成 `src/executor.py` 中的确定性 JSONL 回放日志与 `src/evaluator.py` 黄金集评测器。
6. Chapter 6：运行 `python3 verify.py` 生成 `verification-report.json` 并提交作品审阅。
