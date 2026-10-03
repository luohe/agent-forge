> 状态: 已确认 | 日期: 2026-09-20 | 阶段: 待实施

# Agent Session Management — 前端 TRD

## 关联文档

- 需求来源: [agent-session-management](../01-需求池/agent-session-management.md)
- PRD: [agent-session-management](../02-PRD/agent-session-management.md)
- 其他端 TRD: [后端](./agent-session-management-backend.md)、[数据](./agent-session-management-data.md)
- 架构设计: [agent-session-management-architecture](../04-架构设计/agent-session-management-architecture.md)
- 接口与数据契约: [agent-session-management-api](../05-接口与数据契约/agent-session-management-api.md)
- 交互与流程: [agent-session-management](../06-交互与流程/agent-session-management.md)
- 决策记录: [agent-session-management-decisions](../10-决策记录/agent-session-management-decisions.md)
- 任务拆解与排期: [agent-session-management](../07-任务拆解与排期/agent-session-management.md)
- 测试验收: [agent-session-management](../08-测试验收/agent-session-management.md)
- 发布运维: [agent-session-management](../09-发布运维/agent-session-management.md)

## 1. 概述

Preview 与 Published 共用一套 Session 管理组件。MVP 提供 active/archived 列表、稳定分页、标题搜索、分组、未读、手动/自动归档、恢复，以及仅从 Archived 入口发起的物理删除。

Catalog 只管理元数据；Claude SDK Transcript 是消息与恢复上下文的唯一来源。平台 Session ID 与 SDK Session ID 完全相同。前端不得读取或拼装第二份消息副本，也不得从 SDK 状态推断 Catalog 业务状态。

## 2. 范围与硬约束

- active Session 支持 Resume、分组、未读和 Archive；不在 active 菜单提供 rename 或物理删除。
- 14 天无活动由服务端调度任务自动归档；用户也可手动 Archive。
- 任一 Archive 都清空 `group_id`；Restore 后固定进入 `Ungrouped`。
- 顶部 `New session` 创建到 `Ungrouped`，不继承当前组。
- 物理删除只在 `Archived` 入口提供；删除 Catalog 与唯一 Transcript，不删除 Workspace。
- 管理 mutation 使用 `revision + If-Match`；批量自动归档逐行 CAS，不允许覆盖并发活动。
- `last_activity_at` 由服务端根据 SDK metadata/成功 run 同步；前端仅展示和排序。
- `status` 是 Catalog 业务状态，不从 SDK metadata、Transcript 或运行时状态推断。
- 不实现拖拽排序、Session reorder、group reorder、手工排序字段或相关交互。
- 不建设 binding、generation、SessionStore、PG fallback、消息副本、mutation fence 或 active-run lease。

## 3. 模块结构

```text
web/features/agent-v2/agent-detail/configure/components/preview/
  session-transport.ts
  session-management/
    types.ts
    transport.ts
    query-keys.ts
    use-session-catalog.ts
    use-session-groups.ts
    use-session-mutations.ts
    session-sidebar.tsx
    session-group.tsx
    session-list-item.tsx
    session-archive-dialog.tsx
    session-delete-dialog.tsx
    session-list-state.tsx
    active-session-fallback.ts
    __tests__/
```

不得复制 Preview/Published 两套组件。组折叠是本地 UI 偏好；组归属、未读、计数、生命周期状态和 revision 均来自服务端。

## 4. UI 数据契约

```ts
type SessionPage = {
  items: SessionSummary[]
  next_cursor: string | null
  has_more: boolean
  counts: {
    active_count: number
    ungrouped_count: number
    archived_count: number
  }
}

type SessionSummary = {
  id: string // 同时是 SDK Session ID
  title: string
  status: 'active' | 'archived'
  run_status: 'idle' | 'running'
  group_id: string | null
  unread: boolean
  revision: string
  last_activity_at: string
  created_at: string
}

type SessionGroupSummary = {
  id: string
  name: string
  session_count: number
  revision: string
}
```

- 列表固定按 `last_activity_at DESC, id DESC` 排序；cursor opaque。
- Group 的 `session_count` 与 Archived 的 `archived_count` 均以服务端权威值为准。
- `Archived` 查询全部 archived Session，不保留归档前分组。
- `deleting` 不进入正常列表；detail 返回该状态时禁止 send 和其他 mutation。

## 5. 菜单与交互

### 5.1 Group 菜单

Group 菜单严格只显示以下四项，顺序固定：

1. `Start new session in this group`
2. `New group`
3. `Rename group`
4. `Delete group`

`Start new session in this group` 创建成功后将 Session 归入该组。`Delete group` 仅允许空组；非空组由服务端拒绝。菜单不得出现 reorder、drag、move group 或其他扩展项。

### 5.2 Active Session 菜单

Active Session 菜单严格只显示以下六项，顺序固定：

1. `Resume`
2. `New group from session`
3. `Add to group`
4. `Remove from group`
5. `Mark as unread`
6. `Archive`

行为约束：

- `Resume`：成功打开/恢复后立即标记已读；加载失败不改变未读状态。
- 直接点击打开 active Session：成功打开后立即标记已读；失败保持原状态。
- `New group from session`：新建组并以 Session 当前 revision CAS 移入；任一步失败都刷新权威状态。
- `Add to group`：仅选择同 owner scope 的用户组。
- `Remove from group`：移入 `Ungrouped`；当前已在 `Ungrouped` 时禁用或隐藏。
- `Mark as unread`：立即乐观更新未读点/字体与菜单状态，再携带 revision 提交；冲突或失败回滚并刷新。
- `Archive`：手动归档并清空组归属。

active 菜单不得出现 Rename、Delete、拖拽、reorder 或 group reorder。

### 5.3 顶部、新建、Archived

- 顶部 `New session` 始终创建到 `Ungrouped`。
- Group 菜单中的 `Start new session in this group` 是唯一直接按组创建入口。
- Archived 区显示服务端 `archived_count`，支持分页。
- Archived Session 提供 `Restore` 与 `Delete permanently`；物理删除入口不得出现在 active 列表。
- Restore 后 Session 为 active、`group_id=null`、进入 `Ungrouped`。
- Archive/restore/delete 当前 Session 后，按 next → previous → other loaded active group → fetch → create top-level Ungrouped session → null 回退。

### 5.4 自动归档呈现

服务端定时扫描 `status=active AND last_activity_at < now-14d`。前端无需计时器；列表刷新、窗口聚焦或 mutation refetch 后反映归档结果。当前正在查看的 Session 若被自动归档，禁止继续 send，展示已归档提示，并按统一回退规则选择 active Session。

## 6. Mutation 与缓存

- group create 不需要 `If-Match`；group rename/delete 携带 group revision。
- move、mark unread/read、archive、restore、delete 携带 Session revision。
- 打开/Resume 成功后的 mark-read 使用最新 revision；若与其他 mutation 冲突，刷新后按权威状态收敛，不阻断已成功打开的历史内容。
- 自动归档与用户操作并发时，后端 CAS 决定唯一成功者；前端处理 conflict 后刷新。
- 组计数与 Archived count 可乐观调整，但 mutation 结束必须 invalidate/refetch。
- 搜索 300ms debounce；慢响应不得覆盖新查询；下一页失败保留已加载项。

## 7. 删除与错误状态

- 仅 archived Session 可物理删除；`run_status=running` 时禁用，后端仍做权威检查。
- 确认框明确：永久删除 Catalog 与聊天 Transcript，无法恢复；Workspace 文件保留。
- 后端先以 revision CAS 标记 `deleting`，此后 send 返回 `session_delete_pending`；随后删除 Transcript，再删除 Catalog。
- 删除失败保留上下文并允许重试；不得把超时当成功。物理删除完成后的重复 DELETE 返回 404。
- `session_version_conflict`：回滚乐观状态、刷新并提示冲突。
- `session_busy`：不隐式 Stop，保留当前状态。
- `session_transcript_missing/corrupt/incompatible`：明确显示错误，不伪装为空历史。
- `catalog_unavailable`：保留缓存并禁用 mutation；`runtime_unavailable` 不阻断纯 Catalog 查询。

## 8. 可访问性与验证

- 未读状态同时使用视觉标记与可访问名称，不能只依赖颜色。
- 菜单、对话框、组选择、焦点恢复、错误 live region 支持键盘。
- 测试必须精确断言两个菜单的项目集合和顺序，防止非需求项回流。
- 覆盖顶层新建到 Ungrouped、按组新建、mark unread 即时 UI、成功 open/Resume 标已读、失败不标已读。
- 覆盖手动/自动归档清组、restore 到 Ungrouped、Group/Archived 权威计数与 CAS 冲突回滚。
- 覆盖 active 无物理删除入口、Archived 有物理删除入口、Workspace 保留。
- 覆盖代码和 UI 中不存在 drag/reorder/group reorder 能力。

## 9. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 未读乐观状态与服务端冲突 | revision CAS，失败回滚并 refetch |
| 自动归档覆盖刚发生的活动 | 调度批次逐行 CAS，并以最新 `last_activity_at` 条件更新 |
| last activity 来源漂移 | 只接受 SDK metadata/成功 run 同步，前端不自行写入 |
| 业务 status 被 SDK 状态污染 | Catalog 独立维护，适配层禁止推断 |
| 计数短暂不一致 | 服务端返回权威 Group/Archived counts，mutation 后统一刷新 |
| 唯一 Transcript 丢失 | 显式不可恢复错误，不引入第二消息源 |
