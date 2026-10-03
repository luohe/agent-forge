> 状态: 已确认 | 日期: 2026-09-20

# Agent Session Management — 接口与数据契约

## 关联文档

- PRD: [agent-session-management](../02-PRD/agent-session-management.md)
- 数据 TRD: [agent-session-management-data](../03-TRD/agent-session-management-data.md)
- 后端 TRD: [agent-session-management-backend](../03-TRD/agent-session-management-backend.md)
- 架构设计: [agent-session-management-architecture](../04-架构设计/agent-session-management-architecture.md)
- 交互与流程: [agent-session-management](../06-交互与流程/agent-session-management.md)
- 决策记录: [agent-session-management-decisions](../10-决策记录/agent-session-management-decisions.md)
- 历史消息投影: [agent-session-history-projection](./agent-session-history-projection.md)

## 1. 范围与基线

本文定义 Session Catalog、由 PostgreSQL 提供的 Session Group（SDK 不支持原生 Group）、rename、read/unread、archive/restore/delete、New group from session、Add/Remove group，以及 Preview、Published Web、Service API 上的统一契约。Group/Session reorder 不在本期菜单范围。

```text
active <-> archived
archived -> deleting -> 物理消失
```

平台 `session_id` **就是 SDK Session ID**。MVP 没有 binding 表、generation 映射、reset API 或第二份 Transcript 存储。Claude Transcript 是唯一消息源。

## 2. Surface、路径与认证

以下表中 `<base>` 分别表示：

- Preview Console：`/console/api/agent/{agent_id}/preview`
- Published Web：`/api/agent`
- Published Service API：`/v1/agent`

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `<base>/sessions/catalog` | Session 分页列表 |
| GET | `<base>/sessions/{session_id}` | 详情与历史 |
| PATCH | `<base>/sessions/{session_id}` | rename |
| POST | `<base>/sessions/{session_id}/archive` | archive |
| POST | `<base>/sessions/{session_id}/restore` | restore |
| DELETE | `<base>/sessions/{session_id}` | 可重试物理删除 |
| POST | `<base>/sessions/{session_id}/mark-read` | 标为已读 |
| POST | `<base>/sessions/{session_id}/mark-unread` | 标为未读 |
| POST | `<base>/sessions/{session_id}/group` | Add to group / Remove from group |
| POST | `<base>/sessions/{session_id}/new-group` | New group from session（事务） |
| POST | `<base>/session-groups` | 创建 group |
| GET | `<base>/session-groups` | 列出 group |
| POST | `<base>/session-groups/{group_id}/sessions` | 在组内创建 Session |
| PATCH | `<base>/session-groups/{group_id}` | group rename |
| DELETE | `<base>/session-groups/{group_id}` | 删除空 group |

Preview/Published Web 的旧 `GET .../sessions` 裸数组端点继续兼容。

认证边界：

- Preview：Console Account + App 编辑权限，固定 `runtime_role=preview`。
- Published Web：现有 EndUser/session 登录态，固定 `runtime_role=published`；EndUser 仅作 actor。
- Service API：App API Key，固定 `runtime_role=published`；请求 `user` 不形成私有隔离。
- Published Web 和 Service API 共享同一 App + published Catalog 与 groups。
- 跨 tenant/App/role 或随机 ID 统一返回资源 Not Found。

## 3. 公共数据结构

```ts
type AgentSessionStatus = 'active' | 'archived' | 'deleting'

type AgentSessionSummary = {
  id: string                       // 平台 ID = SDK Session ID
  title: string
  status: AgentSessionStatus
  run_status: 'idle' | 'running'
  group_id: string | null          // null = Ungrouped；archived 必为 null
  unread: boolean                  // App + role 共享的 per-session 状态
  revision: string                 // opaque Catalog revision
  last_activity_at: string
  created_at: string
  updated_at: string
  archived_at: string | null
  auto_archived: boolean | null    // active=null；手动=false；自动=true
  transcript_status: 'available' | 'missing' | 'corrupt'
}

type AgentSessionGroup = {
  id: string
  name: string
  revision: string
  session_count: number            // 该 group 中 active Session 权威计数
  created_at: string
  updated_at: string
}

type AgentSessionCounts = {
  active_count: number
  ungrouped_count: number          // active 且 group_id=null
  archived_count: number
}

type AgentSessionPage = {
  items: AgentSessionSummary[]
  next_cursor: string | null
  has_more: boolean
  counts: AgentSessionCounts       // 同一可信 scope 的权威 Catalog 聚合
}

type AgentSessionGroupList = {
  items: AgentSessionGroup[]
  counts: AgentSessionCounts
}
```

时间均为 RFC 3339 UTC。`revision` 只表示对应 Catalog/Group 记录版本，不存在公开或内部 binding generation。

`deleting` 通常不出现在默认列表；仅管理员诊断或删除重试响应可观察。客户端不得对 deleting Session 发起 send/rename/archive/restore、分组变更或 read/unread。

## 4. Session 分页列表

```http
GET <base>/sessions/catalog?q=<query>&status=active&group_id=<uuid|ungrouped>&unread=<true|false>&limit=50&cursor=<opaque>
```

| 参数 | 规则 |
|---|---|
| `q` | 可选；trim 后为空等同未传；按展示标题做大小写不敏感子串搜索，不搜消息 |
| `status` | 默认 `active`；普通 UI 仅允许 `active`、`archived` |
| `group_id` | 可选；UUID 或字面量 `ungrouped`；Archived 通过 status 表示，不使用 group ID |
| `unread` | 可选；按共享的 per-session 未读状态筛选 |
| `limit` | 默认 50，范围 1..100 |
| `cursor` | 服务端 opaque stable cursor |

默认排序为 `last_activity_at DESC, id DESC`。cursor 绑定 schema version、规范化 q、status、group filter、scope 和排序边界，并受签名/MAC 保护。不可解析、篡改、过期或条件不匹配返回 `invalid_session_cursor`，不得静默回第一页。

实时写入可能移动条目；契约保证 keyset 边界稳定，不保证数据库快照。`counts` 始终由 PostgreSQL Catalog 按同一 scope 权威聚合，不由当前页 items 数量推算。

## 5. Group 列表与 CRUD

### 5.1 List Groups

```http
GET <base>/session-groups
```

按稳定创建顺序返回真实 group；每项 `session_count` 是该 group 的 active Session 权威计数，响应 `counts` 提供 active/Ungrouped/Archived 权威分区计数。响应不包含伪 group：

- Ungrouped 由 Session `group_id=null` 表示；
- Archived 由 Session `status=archived` 表示；
- `collapsed` 为个人 UI 偏好，MVP 不在服务端共享模型中返回或持久化。

### 5.2 Create Group

```http
POST <base>/session-groups
Content-Type: application/json

{ "name": "重要会话" }
```

name trim 后 1..100 字符，不得包含控制字符。同 scope 标准化名称冲突与其他名称校验失败统一返回 `invalid_session_group_name`。成功返回 201、完整 group，并在 `ETag` 返回 revision。

### 5.3 Rename Group

```http
PATCH <base>/session-groups/{group_id}
If-Match: "<group-revision>"
Content-Type: application/json

{ "name": "新名称" }
```

成功返回 200 和新 ETag。revision 冲突返回 `session_group_version_conflict`。

### 5.4 Delete Group

```http
DELETE <base>/session-groups/{group_id}
If-Match: "<group-revision>"
```

仅当没有任何 Session 引用时删除。非空返回 `session_group_not_empty`，不得自动把成员移到 Ungrouped。archive 已清空 group_id，因此 archived Session 不引用原 group。成功返回 204；Group 不存在或已删除返回 404 `session_group_not_found`。

## 6. Session Detail 与唯一消息源

详情响应包含 Catalog metadata 和现有消息投影：

```json
{
  "session_id": "sdk-session-id",
  "session": {
    "id": "sdk-session-id",
    "title": "分析任务",
    "status": "active",
    "run_status": "idle",
    "group_id": null,
    "unread": false,
    "revision": "7",
    "last_activity_at": "2026-09-20T10:15:00Z",
    "created_at": "2026-09-20T10:00:00Z",
    "updated_at": "2026-09-20T10:15:00Z",
    "archived_at": null,
    "auto_archived": null,
    "transcript_status": "available"
  },
  "messages": []
}
```

- `messages` 只从唯一 Claude Transcript 投影。
- archived 返回 `session_archived`；deleting 返回 `session_delete_pending`。
- Transcript 缺失、损坏或不兼容不得以空消息冒充。
- 不从 Catalog、Workspace、`Conversation` 或 `Message` 恢复内容。
- resume 使用当前 App + role 最新有效配置；Catalog 不绑定历史配置或模型。
- 详情成功返回后必须将该 Session 标为已读：实现可在详情成功路径自动 CAS 更新，或由客户端紧接着调用 mark-read；Transcript 读取失败不得清除 unread。

## 7. Rename / Read 状态 / Archive / Restore

### 7.1 Rename

```http
PATCH <base>/sessions/{session_id}
If-Match: "<session-revision>"
Content-Type: application/json

{ "title": "新的标题" }
```

标题 trim 后 1..255 字符且不含控制字符。成功返回完整 summary 和新 ETag。archived/deleting 拒绝。重复相同标题可幂等返回当前结果。

### 7.2 Mark Read / Unread

```http
POST <base>/sessions/{session_id}/mark-read
POST <base>/sessions/{session_id}/mark-unread
If-Match: "<session-revision>"
```

成功返回完整 summary 和新 ETag。`unread` 是 App + role 共享的 per-session 状态，actor 仅用于审计。active/archived 均允许，deleting 返回 `session_delete_pending`。

### 7.3 Archive

```http
POST <base>/sessions/{session_id}/archive
If-Match: "<session-revision>"
```

- 仅 `run_status=idle` 可 archive；running 返回 `session_busy`，不查询外部运行状态。
- 成功以 revision CAS 原子更新 active→archived，并在同一写入中清空 group_id；不删除 Transcript 或 Workspace。
- 已 archived 可幂等成功；过期 revision 优先返回冲突。

### 7.4 Restore

```http
POST <base>/sessions/{session_id}/restore
If-Match: "<session-revision>"
```

成功只更新 archived→active、清空 archived_at，group_id 保持 null，因此进入 Ungrouped。它不预热 Runtime，不修改 Transcript/Workspace。已 active 可返回当前结果；过期 revision 优先返回冲突。

## 8. Group 与 Session 菜单动作

### 8.1 Add / Remove Group

```http
POST <base>/sessions/{session_id}/group
If-Match: "<session-revision>"
Content-Type: application/json

{ "group_id": "group-uuid-or-null" }
```

非 null group ID 必须由服务端校验为同 tenant/App/role 的可信 group；null 表示 Remove from group、回到 Ungrouped。仅 active、idle Session 可操作。

### 8.2 New Group from Session

```http
POST <base>/sessions/{session_id}/new-group
If-Match: "<session-revision>"
Content-Type: application/json

{ "name": "新分组" }
```

服务端在一个 PG 事务内创建 group 并移动该 Session；任一步失败整体回滚。成功返回 `{ "group": AgentSessionGroup, "session": AgentSessionSummary }`。

### 8.3 在组内创建 Session

```http
POST <base>/session-groups/{group_id}/sessions
Content-Type: application/json

{}
```

服务端先校验路径 group 属于可信 scope，再创建 SDK Session 和 Catalog 行并设置该 `group_id`。顶部通用 create 不接收客户端 group，固定创建为 `group_id=null`。

本期 group 菜单严格只有创建、组内创建 Session、重命名、仅空组删除；Session 菜单提供 New group from session、Add/Remove group。没有 group/session reorder API。折叠状态仅存 UI 本地。

## 9. 自动归档与 SDK 同步

- 后台任务以服务端时钟判断 `last_activity_at` 超过 14 天，仅 CAS `active + idle → archived`；running/deleting 跳过。
- 自动归档与手动 archive 都清空 group_id；自动设置 `auto_archived=true`，手动设置 false；restore 后进入 Ungrouped，`auto_archived=null`。
- SDK `list_sessions` 同步仅更新存在性、`last_modified`、自动标题和 `transcript_status`。SDK 无业务 status；不得覆盖 Catalog 的 lifecycle、run_status、group_id、unread、custom_title 或 auto_archived。

## 10. Delete Session

```http
DELETE <base>/sessions/{session_id}
If-Match: "<session-revision>"
```

语义：

1. 仅 archived Session 可删除，且必须 `run_status=idle`；active 返回 `session_not_archived`，running 返回 `session_busy`。
2. 服务端以 revision CAS 原子改为 deleting；不查询外部运行状态。提交后新 send 必须返回 `session_delete_pending`。
3. 服务端物理删除唯一 Claude Transcript；对仍存在的 deleting 行重试时，文件不存在视为成功。
4. Transcript 删除成功后物理删除 Catalog 行。
5. 文件删除失败返回 503 `session_delete_pending`，Catalog 保持 deleting；客户端可在行仍存在时重试同一 DELETE。
6. 重试 deleting Session 可携带最近一次 DELETE 响应返回的 deleting revision；服务端继续删除并收敛，不创建副本。
7. Catalog 行物理删除后不保留墓碑或幂等记录；任何重复 DELETE 与随机/越权 ID 统一返回 404 `session_not_found`，不承诺幂等 204。
8. 删除只影响 Catalog 与唯一 Transcript，绝不删除 Workspace，也绝不复制 Transcript。

首次成功完成物理删除返回 204。首次请求必须带 `If-Match`；本契约不要求 `Idempotency-Key`。

## 10. Send 与删除并发契约

所有新输入入口必须携带当前 Session revision，并在投递 Runtime 前对 Catalog 做 CAS：

- `active + idle + expected revision`：原子改为 running 并递增 revision，随后允许执行；
- active + running：返回 `session_busy`；
- archived：返回 `session_archived`；
- deleting：返回 `session_delete_pending`；
- revision 不匹配：返回 `session_version_conflict`；
- 不存在或跨 scope：返回 `session_not_found`。

run 成功、失败、取消或超时结束后，按 `id + run_status=running + run_token` 条件回 idle 并递增 revision；mark-read 或 SDK metadata 同步可以更新 revision，但不能阻止持有正确 run_token 的终态释放。delete 只允许 archived+idle 以 revision CAS 转为 deleting；提交后任何新 send 都被拒绝。不查询任何外部运行状态，也不引入 mutation fence、active-run lease 或 generation 协议。

## 11. 旧裸数组兼容

Preview 与 Published Web 旧端点继续返回裸数组：

```json
[
  { "session_id": "sdk-session-id", "title": "标题", "updated_at": 1789898400000 }
]
```

- 只返回 active Session，最多 100 条；
- 排序与活动列表一致；
- 不返回 revision、group、config/model 或内部状态；
- 数据只来自 Catalog，消息不来自旧 Message 表。

## 12. 统一错误响应与字典

```json
{
  "code": "session_version_conflict",
  "message": "The session changed; refresh and retry.",
  "request_id": "..."
}
```

| HTTP | code | 可重试 | 场景 |
|---:|---|---|---|
| 400 | `invalid_session_cursor` | 否 | cursor 格式、签名、版本、筛选或 scope 错误 |
| 400 | `invalid_session_title` | 否 | title 非法 |
| 400 | `invalid_session_group_name` | 否 | group name 非法 |
| 404 | `session_not_found` | 否 | Session 不存在或被 scope 隐藏 |
| 404 | `session_group_not_found` | 否 | Group 不存在或被 scope 隐藏 |
| 409 | `session_archived` | 先 restore | 动作要求 active，但已归档 |
| 409 | `session_delete_pending` | 仅重试 DELETE | Session 已进入删除流程 |
| 409 | `session_busy` | 是 | 正在运行，不可归档/删除 |
| 409 | `session_version_conflict` | 刷新后 | Session revision 不一致 |
| 409 | `session_group_version_conflict` | 刷新后 | Group revision 不一致 |
| 409 | `session_group_not_empty` | 移空后 | 仅允许删除空 group |
| 410 | `session_transcript_missing` | 否 | Catalog 存在但唯一 Transcript 缺失 |
| 422 | `session_transcript_corrupt` | 否 | Transcript 无法解析 |
| 422 | `session_incompatible` | 升级/迁移 | Transcript/SDK 格式不兼容 |
| 503 | `catalog_unavailable` | 是 | Catalog 查询或事务不可用 |
| 503 | `runtime_unavailable` | 是 | Runtime/Node 不可用 |
| 503 | `session_delete_pending` | 是 | Transcript 文件删除失败，deleting 状态保留 |

认证失败沿用平台标准 401/403。错误详情不得包含消息正文、Workspace 内容、宿主路径或凭据。

## 13. 审计与契约测试

- 所有查询和 mutation 使用可信 `tenant_id + app_id + runtime_role`。
- actor 只用于审计，不参与授权或列表过滤。
- 审计记录 scope、session/group、action、旧/新 revision 与结果，不记录 Transcript 内容。
- 契约测试覆盖三类 surface、旧裸数组、stable cursor、unread/auto_archived 字段、group 菜单端点、New group from session 事务、空组删除、14 天自动归档、delete 重试以及 send/deleting 竞态。
- 明确断言删除不触碰 Workspace、不创建 Transcript 副本，消息始终只来自 Claude Transcript。