---
paths:
  - 'api/**/*.py'
---

# Dify 多租户边界规则

- 租户拥有的数据读写必须按完整 owner chain 限定，不能只凭前端传入的 resource id。
- 在 payload、API、Celery、WebSocket/SSE、tool call 等边界之后，必须从可信数据库状态重建内部引用。
- `tenant_id`、`workspace_id`、`account_id`、`app_id`、`session_id` 等边界字段要贯穿受影响层。
- 异步 task payload 不可直接信任；task 内需要重新校验资源归属和权限。
- 不要在前端或 SDK runtime 中承担最终鉴权；后端必须强制执行租户和 RBAC 边界。
- 涉及文件、知识库、插件、MCP、credential、Agent runtime 的访问必须明确租户授权范围。
