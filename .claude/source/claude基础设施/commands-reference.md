# Commands Reference

## /dify:review-changes

### 适用场景

提交前、大改后、修复后，对当前 git diff 做多维 review。

### 流程

1. 读取 git diff。
2. 按路径分派 backend/frontend/e2e/docker/docs/security reviewer。
3. 汇总 findings。
4. 对高风险 findings 做验证。
5. 输出 confirmed findings 和推荐验证命令。

### 输出

- confirmed issues
- risk level
- affected files
- recommended tests
- follow-up TODO

## /dify:scan-deletion <target>

### 适用场景

删除旧 Dify workflow/agent/runtime 相关模块前使用。

### 输入

- `target`：文件路径、目录、symbol、业务模块名。

### 流程

1. 调用 deletion-impact-scanner。
2. 扫描 imports/routes/celery/frontend/docker/tests/docs。
3. 输出 delete/stub/preserve/investigate 分类。
4. 给出删除计划和验证命令。

### 注意事项

- 不要把文件名含 `workflow` 作为可删除依据。
- DB model / migration 删除需要额外确认。

## /dify:audit-stubs

### 适用场景

扫描过渡态 stub、no-op、NotImplementedError、TODO。

### 流程

1. 调用 stub-debt-auditor。
2. 找到所有 stub 候选。
3. 分析引用方和运行时可达性。
4. 按 P0/P1/P2/P3 排序。
5. 输出删除、替换、保留建议。

## /dify:api-surface-diff

### 适用场景

前后端接口对齐、删除 API 后检查、迁移 generated client 前后检查。

### 流程

1. 扫描后端 routes。
2. 扫描 docs/action API 文档。
3. 扫描前端调用。
4. 找出后端已删但前端仍调用、文档存在但代码不存在、手写 REST helper 等风险。

## /dify:agent-sdk-plan <entry>

### 适用场景

把旧 Dify app/agent/workflow/chat execution 入口迁移到 Claude Agent SDK 前使用。

### 流程

1. 找旧入口。
2. 找前端调用。
3. 找 tenant/permission/app model。
4. 设计 SDK session/cwd/env/permission/message streaming。
5. 调用安全 reviewer。
6. 输出分阶段实施计划。

## /dify:runtime-security-review

### 适用场景

涉及 Claude Agent SDK、MCP、工具权限、多租户运行目录、WebSocket/HIL 权限确认时使用。

### 检查项

- tenant isolation
- cwd isolation
- env secret
- MCP permissions
- Bash/File tool permissions
- WebSocket/HIL permission chain
- audit log
- session ownership

## /dify:docs-action-scan <path>

### 适用场景

整理或引用 docs/action 文档前使用。

### 输出

- 文档类型：计划 / 总结 / 目标形态 / API 索引
- 时效性
- 与当前代码是否一致
- 后续需要回查的代码位置

## /dify:verify-startup

### 适用场景

修改后不知道该跑什么验证命令时使用。

### 输出

- backend targeted test
- frontend typecheck/test
- docker compose config
- e2e 建议
- 不默认启动长服务

## /dify:workflow-removal-audit

### 适用场景

专项检查 workflow 删除残留。

### 检查项

- 旧 workflow engine imports
- 前端 workflow editor remnants
- route/API remnants
- celery queue remnants
- env/docker remnants
- tests/docs remnants
- 误删边界：RAG、文件上传、签名、共享基础设施
