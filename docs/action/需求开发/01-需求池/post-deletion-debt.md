# 删除后技术债待办

> 状态: 已确认 | 日期: 2026-08-06

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)
- PRD: [agent-sdk-mvp](../02-PRD/agent-sdk-mvp.md)
- 归档参考: [cleanup-plan](../99-归档/post-deletion-debt-cleanup-plan.md)
- 归档参考: [stub-debt-audit](../99-归档/stub-debt-audit.md)

本文记录 Dify legacy Agent/Workflow 执行层删除后，需要在 AgentForge 阶段重新实现或对接的功能点。

---

## P0：Webhook Trigger 对接 AgentForge Runtime

**当前状态：** 路由 + 模型 + 配额壳已保留，执行逻辑已移除。

**退出条件：** AgentForge runtime 支持 webhook 触发的 agent 执行。

**需要做的：**

- `api/services/trigger/webhook_service.py` 中 `trigger_workflow_execution` 目前抛 `NotImplementedError`，需替换为 AgentForge runtime 调用
- 确认 `WebhookTriggerData` 输入格式是否适配 AgentForge（可能需要重新定义）
- `sync_webhook_relationships` 中 `TRIGGER_WEBHOOK_NODE_TYPE = ""`（空字符串），需要在 AgentForge agent graph 就绪后更新为实际 node type
- `sync_webhook_when_app_created.py` 事件处理器目前调用空操作的 `sync_webhook_relationships`，需在 graph 更新后生效

**保留的可复用基础设施：**

- `/triggers/webhook/<id>` 和 `/triggers/webhook-debug/<id>` 路由
- `WorkflowWebhookTrigger` 数据模型和数据库表
- 请求解析（5 种 content-type：JSON/Form/Multipart/OctetStream/Text）
- 参数校验框架
- 配额检查（`QuotaService.reserve`）
- Debug 事件总线（`TriggerDebugEventBus`）
- `generate_webhook_response`（按 node 配置返回 HTTP 响应）

## P1：Data Migration 重新实现 AgentForge 资源类型

**当前状态：** 已清理 workflow_tool 分支，保留 App DSL / API Tool / MCP Tool 导入导出。

**退出条件：** AgentForge 定义了新资源类型（Agent Config / Skills / Rules / Memory）且需要跨环境迁移。

**需要做的：**

- 在 `ResourceType` 和 `DependencyKind` 枚举中加入 AgentForge 资源类型
- 实现新的 `_export_agent_config` / `_import_agent_config` 等方法
- `DependencyDiscoveryService` 需要适配 AgentForge agent 定义格式（当前绑定 workflow graph DSL）
- `MigrationPackage` 数据结构需要扩展新字段
- CLI wizard 需要加入新资源类型的选择流程

## P2：Trigger Controller Plugin 处理链

**当前状态：** `/triggers/plugin/<endpoint_id>` 路由已修复，只保留 `TriggerSubscriptionBuilderService`。

**退出条件：** AgentForge 需要插件触发（非 webhook 类型）时，需要新增 handler 到处理链。

**需要做的：**

- 如果 AgentForge 引入新的 plugin trigger 类型，在 `api/controllers/trigger/trigger.py` 中添加新 handler
- 当前是单 handler 直接调用，如需多 handler 可恢复处理链模式
