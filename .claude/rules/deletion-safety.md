---
paths:
  - 'api/**'
  - 'web/**'
  - 'docker/**'
  - 'e2e/**'
  - 'cli/**'
  - 'packages/**'
---

# 删除安全规则

- 删除目录、模块、route、task、model、配置或前端页面前，先做引用和运行时可达性扫描。
- 删除结论分为：`delete`、`stub`、`replace`、`preserve`、`investigate`；证据不足时必须标记 `investigate`。
- 大删除应先输出影响面报告，不在扫描阶段直接删除。
- 特别谨慎处理 `api/models/**`、migrations、tenant/RBAC/auth、docker/env、Celery queues、generated clients。
- 删除后至少做最小验证：后端 targeted test/type/lint、前端 typecheck/test、API surface diff 或 E2E/manual checklist。
- 保留 stub 时必须记录退出条件，避免临时兼容长期化。
