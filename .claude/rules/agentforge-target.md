---
paths:
  - 'api/**'
  - 'web/**'
  - 'cli/**'
  - 'e2e/**'
  - 'docs/action/目标形态/**'
  - 'docs/action/claude基础设施文档/**'
---

# AgentForge 目标形态规则

- 当前仓库正在从 Dify 迁移到 AgentForge：保留 Dify 多租户、RBAC、知识库、插件、MCP、PostgreSQL、Redis、Celery、Docker 等基座。
- 不重建 legacy Dify workflow engine、旧 Agent Backend、旧 sandbox 或 Socket.IO workflow collaboration。
- 新执行层优先围绕 Claude Agent SDK、Commands、Agents、Skills、Rules、Memory、MCP、Hooks、LSP 设计。
- 涉及 Agent runtime 时必须设计 session、cwd/env 隔离、permission/HITL、streaming、audit log 和租户边界。
- `workflow` 命名不是删除依据；确认其是否属于旧 workflow 引擎，还是文件、RAG、插件、MCP、Celery 等共享基础设施。
