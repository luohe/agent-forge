# 删除后技术债待办

> 状态: 已确认 | 日期: 2026-08-06

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)
- PRD（旧方案已废弃归档）: [agent-sdk-mvp](../99-归档/agent-sdk-mvp-legacy/02-PRD-agent-sdk-mvp.md)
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

## P0：删除 Agent App 未拆除运行时容器 / 本地目录 / 节点内存

> 状态: 已完成 | 日期: 2026-08-30

### 修复结论（2026-08-30）

采用**方案 A**：删除主链（异步 `remove_app_and_related_data_task`）通知 node 拆容器 + 删本地目录。commit `d276072`（已合入 main）。

- `api/core/agent_sdk/adapters/node_agent_client.py`：新增 `destroy(app_id)`（对称 `ensure`，POST `/nodes/apps/{app_id}/destroy`）。
- `api/core/agent_sdk/node/http_surface.py`：新增 `_destroy` handler + 路由——`manager.destroy(app_id)` 删容器，再 `shutil.rmtree(_app_data_path, ignore_errors=True)` 全删本地目录（workspace+claude，方案 A）；目录删除失败仅记 warning。
- `api/tasks/remove_app_and_related_data_task.py`：`_delete_agent_app_instance` 修顺序——**先读** `AgentAppInstance` 行拿 `node_id`（删行前）→ `_notify_node_destroy` 通知 node → **再删** DB 行 + Redis。node 不可达仅记 warning 不抛（靠 node 重启 `remove_labelled` 兜底）；`node_id` 从按 `tenant_id` 过滤的行读取，不信 payload。
- 回归测试全绿：`test_node_agent_client.py`、`test_node_http_surface.py`、`test_remove_app_and_related_data_task.py`（destroy 发 POST、删容器+目录、目录不存在不报错、先读 node_id 再删行的顺序、node 通知失败被吞不抛）。
- 真实 E2E：造 agent → 容器+目录起来 → 删除 → 容器被 remove、`agent-apps/{app_id}/` 目录消失、DB 行 + Redis 键清除，异步耗时 0.59s。

节点内存 `SessionRegistry` / `SessionActor` 随容器销毁一并回收（只在容器内 Runner 实例化），无需单独处理。

以下为原始需求记录，保留备查。

---

**现象（实证）：** 删除 Agent App 后，DB 与 Redis 清理干净，但**容器残留**。定位删除 405 时抓到活证据：运行中容器 `priceless_kilby` 的 label `agentforge-app=fa2f43ab-...`，而该 app 已不在 DB agent 列表中；`~/.agentforge/agent-apps/fa2f43ab-.../` 目录也残留。

**根因：**

- `AppService.delete_app` → `remove_app_and_related_data_task` → `_delete_agent_app_instance` 只清 `agent_app_instances` 行 + Redis 水位 `agent:app:runtime:{app_id}`，注释明确写 "Container / local-dir teardown on the node is a separate concern"。
- `app_was_deleted` 信号**无任何订阅者**；删除链**从不调用** node 的 `destroy(app_id)`。
- node 侧**有** `ContainerManager.destroy` / http_surface 的 destroy 能力，但删除时无人触发。
- 结果：容器只能靠 **agent-node 重启时 `remove_labelled` 兜底** 或 idle 断开被动清理，删除动作本身不拆容器。

**未清理清单：**

- App 运行时容器（残留，直到 node 重启）
- `~/.agentforge/agent-apps/{app_id}/` 本地目录（workspace/claude/runtime）
- node 内存的 `SessionRegistry` / `SessionActor`（若该 app 有活跃会话）

**退出条件：**

- 删除 Agent App 后，其容器被拆除、本地目录被清理（或按保留策略明确归档）、node 内存 registry 中该 app 的 actor 被关闭。
- 覆盖回归测试：删除链触发 node teardown；node 收到 destroy 后容器/目录/actor 均清理。

**候选方案（待评审）：**

- 方案 A：删除链（Celery task 或 `app_was_deleted` handler）调用 node client 的 `destroy(app_id)`，由 node 统一拆容器 + 删目录 + 关 actor。需把 node client / 节点解析注入到 worker 上下文。
- 方案 B：仅依赖 node 重启兜底 + 增加一个定期 reaper（对比 DB 与在跑容器，清理孤儿）。弱一致，但不改删除主链。

**涉及文件：**

- `api/tasks/remove_app_and_related_data_task.py`（`_delete_agent_app_instance`）
- `api/services/app_service.py`（`delete_app` / `app_was_deleted`）
- `api/core/agent_sdk/node/http_surface.py`、`ContainerManager.destroy`（node 拆除入口）
- `api/controllers/console/agent/roster.py`（`RosterAgentDetailApi.delete`，删除入口）

**备注：**

- 本缺口在修复「DELETE /agent/<id> 返回 405」（roster 加 delete 方法复用 delete_app）时发现；405 修复是纯增益、DB/Redis 级联正确，已单独提交。容器 teardown 是**更早就存在**的独立缺口，非该次修复引入。
- 与 [[agent-preview-session-resume]] 的会话生命周期相关：teardown 时若不关 actor，与 resume 的持久化语义需一并对齐。
