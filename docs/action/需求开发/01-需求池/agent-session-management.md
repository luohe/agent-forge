> 状态: 已确认 | 日期: 2026-09-20

# Agent Session 管理

## 关联文档

- 总体路线: [AgentForge 开发路线图](../00-总体规划/roadmap.md)
- PRD: [Agent Session 管理 PRD](../02-PRD/agent-session-management.md)
- 交互与流程: [Agent Session 管理交互与流程](../06-交互与流程/agent-session-management.md)
- 决策记录: [Agent Session 管理决策记录](../10-决策记录/agent-session-management-decisions.md)
- 既有历史投影: [agent-session-history](./agent-session-history.md)
- Service API 信任边界: [agent-service-api](../02-PRD/agent-service-api.md)
- Workspace 边界: [agent-workspace-files](../02-PRD/agent-workspace-files.md)

## 一句话需求

为 Preview 与 Published Agent 提供稳定分页、搜索、改名、平台分组、未读、自动/手动归档恢复和物理删除能力；MVP 让平台 Session ID 与 Claude SDK Session ID 直接使用同一 ID，并以 Claude Transcript 作为全项目唯一消息存储。

## 优先级

P1，待实施。

## 背景与问题

当前 Session 已具备创建、续聊、列表和历史读取能力，但管理面仍不完整：

- 列表直接来自 Claude SDK 本地 Transcript 投影，缺少跨请求稳定分页；
- 标题只能展示 SDK 的 `custom_title` 或 `summary`，没有平台 rename 契约；
- Session 数量增加后缺少用户分组、折叠和组内计数；
- 没有 archive/restore 与物理删除闭环；
- 列表失败在前端被降级为空列表，无法区分“确实为空”和“读取失败”；
- 现有过渡 ownership adapter 不提供持久化授权和管理元数据。

当前事实可由以下代码路径核实：

- Preview 列表入口：`api/controllers/console/agent/preview_sessions.py`
- Published 列表入口：`api/controllers/web/agent_sessions.py`
- Runtime 用例边界：`api/core/agent_sdk/application/session_runtime/facade.py`
- Session 契约与 `RuntimeRole`：`api/core/agent_sdk/application/session_runtime/contracts.py`
- Claude SDK Transcript 列表投影：`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`
- 当前过渡 ownership adapter：`api/services/agent_session_ownership.py`
- 当前列表 UI：`web/features/agent-v2/agent-detail/configure/components/preview/session-list.tsx`
- 当前 Preview/Published transport：`web/features/agent-v2/agent-detail/configure/components/preview/session-transport.ts`

## 产品基线

1. Session 的可见性与授权边界是 **App + `runtime_role`**；Preview 与 Published 互不可见。
2. `created_by`、`last_actor` 仅用于审计与追溯，不用于过滤列表或拒绝同一边界内的访问。
3. Service API 延续 App 级完全信任：同一 App 的有效 API Key 属于同一信任域，不做 EndUser 级 Session ownership。
4. Preview 与 Published 的 Runtime、Transcript 和 Catalog 记录物理隔离；同一 role 下的 Session 共享该 role 的 Workspace，不创建 Session 独立 Workspace。
5. MVP 不解耦平台 Session ID 与 Claude SDK Session ID：创建、访问、恢复和删除均直接使用同一个 `session_id`。未来只有确认存在实际演进必要时才另立方案。
6. 新增轻量 Session Catalog，只承载管理元数据、状态和查询索引；其中 `run_status=idle|running` 是发送与删除竞争的权威状态，不保存任何消息内容。
7. 全项目只有一份消息，即 Claude Transcript。禁止 SessionStore、PostgreSQL fallback、旧 `Conversation` / `Message` 或其他形式的消息副本。
8. 删除/发送并发只使用 Catalog 状态、`revision` 与 CAS 协调，不引入 mutation fence 或 active-run lease。
9. Claude Agent SDK 不提供原生 Group；Group、`group_id`、archive 与 unread 均由平台 PostgreSQL Session Catalog 实现和管理。
10. SDK Session metadata 只作为同步输入：可提供 Session 存在性、`last_modified`、标题、tag 等；Catalog 同步 `last_activity_at`、有效标题和 Transcript 可用性，`run_status` 只来自平台运行链。

## MVP 范围

- Session 列表、标题搜索和基于确定性排序键的稳定分页；
- Session rename 与平台 unread 状态；用户可手动 `Mark as unread`，Session 成功打开或 Resume 后自动标记为 read；
- 手动 archive/restore，以及连续 14 天无活动自动进入 `Archived Sessions`；archive 必须清空 `group_id`，restore 必须进入 `Ungrouped`；
- App + `runtime_role` 边界内的平台分组：顶部 `New session` 创建的 Session 默认 `group_id=null`；Group 菜单仅含 `Start new session in this group`、`New group`、`Rename group`、`Delete group`，且仅空组可删；
- active Session 菜单仅含 `Resume session`、`New group from session`、`Add to group` 子菜单、`Remove from group`、`Mark as unread`、`Archive session`；不适用项按当前状态禁用或隐藏；`New group from session` 创建组并将该 Session 移入，archived Session 不可 move；
- `Ungrouped` 与 `Archived Sessions` 两个系统分区；每个组返回权威 `session_count`，列表返回 `ungrouped_count`、`archived_count` 等权威计数；物理删除保留在 Archived Session 菜单或归档管理入口，不混入 active Session 菜单；
- 物理删除：删除 Catalog 记录和该 Session 唯一的 Claude Transcript，不删除共享 Workspace；
- 运行中禁止删除；send/delete 仅通过 Catalog `run_status` 与 `revision` CAS 竞争，不查询或依赖外部 Runtime run state；Catalog 进入删除状态后拒绝新的 send；
- loading、empty、搜索无结果、无权限、Session 不存在、已归档、运行中、版本冲突、Catalog/Runtime/Transcript 不可用等明确状态；物理删除完成后重复 `DELETE` 返回 404，不使用墓碑或幂等 204。

## 非目标

- 平台 Session ID 与 Claude SDK Session ID 的解耦或映射层；
- SessionStore、PostgreSQL 消息 fallback、消息双写或任何消息副本；
- mutation fence、active-run lease 或另一套并发协调基础设施；
- fork/分支 Session；
- 文件归因到 Session；
- 消息全文搜索；
- Session 独立 Workspace；
- 删除或清空共享 Workspace；
- EndUser/Account 级 Session 私有化；
- 跨 App 或 Preview/Published 移动 Session；
- SDK 原生 Group、SDK 持久化 group/archive/unread，或从 SDK metadata 推导平台 `run_status`；
- 归档后自动物理清理、TTL 删除或保留原 `group_id`。

## 预期价值

- 长期 Session 数量增长后仍可可靠浏览、分组和定位；
- 用户可明确整理、归档并永久删除不再需要的 Session；
- 单一消息事实源消除恢复路径和消息副本之间的一致性问题；
- Preview、Published、Web 与 Service API 共享一致的 App + role 边界；
- 简单 Catalog CAS 覆盖 MVP 的发送/删除竞态，不提前建设复杂协调机制。

## 完成口径

本需求当前为“已确认、待实施”。状态不得提前升级，需等待代码、迁移、接口、前端交互和测试全部落地并通过验收。
