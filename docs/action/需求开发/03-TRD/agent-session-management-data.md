> 状态: 已确认 | 日期: 2026-09-20

# Agent Session Management — 数据 TRD

## 关联文档

- PRD: [agent-session-management](../02-PRD/agent-session-management.md)
- 后端 TRD: [agent-session-management-backend](./agent-session-management-backend.md)
- 架构设计: [agent-session-management-architecture](../04-架构设计/agent-session-management-architecture.md)
- 接口与数据契约: [agent-session-management-api](../05-接口与数据契约/agent-session-management-api.md)
- 决策记录: [agent-session-management-decisions](../10-决策记录/agent-session-management-decisions.md)
- 现有 Session 契约: [claude-agent-sdk-client-migration-session-contract](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 1. 范围与事实源

本期新增轻量 Session Catalog 与 Session Group 数据模型。Claude Agent SDK **不支持原生 Group**，因此 Group 由 PostgreSQL `agent_session_groups` 承担；Catalog 负责授权边界、展示元数据、分组、未读和管理生命周期。**平台 Session ID 就是 Claude Agent SDK Session ID**，MVP 不引入 binding 表、generation 映射或第二套会话身份。

全项目唯一消息源是 Claude Transcript。Catalog 不保存消息正文，旧 `Conversation`、`Message`、`agent_runtime_sessions` 不得作为 Claude 会话消息源，也不得用于补写、恢复或拼接 Transcript。

| 事实源 | 权威内容 | 明确不负责 |
|---|---|---|
| `agent_sessions`（PostgreSQL） | Session ID、tenant/App/runtime role、生命周期、标题、分组、未读状态、revision、活动时间、删除一致性状态 | 消息正文、工具结果、Workspace 文件、运行配置、模型选择 |
| `agent_session_groups`（PostgreSQL） | SDK 不提供的 App + runtime role 范围共享分组名称 | Session 状态、消息、个人 UI 折叠偏好 |
| Claude Transcript | 完整对话、工具块、resume 上下文和 SDK metadata | 产品授权、用户标题、分组、Workspace 内容 |
| Workspace（持久目录） | `tenant_id + app_id + runtime_role` 范围内 Agent 可见文件 | Transcript、Session 列表和分组 |

Catalog、Transcript 与 Workspace 不能互相反向重建。配置和 model 不进入 Catalog；resume 按 App + role 获取当时最新有效配置。

## 2. `agent_sessions`：管理 Catalog

建议字段：

| 字段 | 类型 | 约束与语义 |
|---|---|---|
| `id` | varchar(255) | 主键；值等于 SDK Session ID，同时是公共 API Session ID |
| `tenant_id` | UUID | 必填，授权边界组成部分 |
| `app_id` | UUID | 必填，授权边界组成部分 |
| `agent_id` | UUID nullable | 来源/诊断信息，不得单独授权 |
| `runtime_role` | varchar(16) | `preview` / `published` |
| `lifecycle` | varchar(16) | `active` / `archived` / `deleting` |
| `run_status` | varchar(16) | `idle` / `running`；新 Session 为 `idle`，由 send/delete 的 revision CAS 协调 |
| `run_token` | UUID nullable | run 抢占成功时生成；终态按 `id + running + run_token` 释放，避免 read/unread 或 metadata revision 更新导致永久 running |
| `group_id` | UUID nullable | 同 scope 分组；null 表示 Ungrouped；archive 必须清空，restore 固定进入 Ungrouped |
| `unread` | boolean | Session 级未读状态；默认 `false`；App + role 共享视图下为共享状态，不按 actor 拆分 |
| `auto_title` | varchar(255) nullable | SDK metadata 投影 |
| `custom_title` | varchar(255) nullable | 用户 rename 结果，不被 SDK 覆盖 |
| `effective_title` | varchar(255) | `COALESCE(custom_title, auto_title, 默认无标题值)` |
| `normalized_effective_title` | varchar(255) | 标准化搜索投影 |
| `revision` | bigint | 从 1 开始；每次 Catalog mutation 成功后递增 |
| `last_activity_at` | timestamptz | 已提交运行活动时间；活动列表排序第一键 |
| `created_at` / `updated_at` | timestamptz | Catalog 时间；`updated_at` 不作为活动列表游标 |
| `archived_at` | timestamptz nullable | archived 时设置，restore 时清空 |
| `auto_archived` | boolean nullable | 自动归档为 true，手动归档为 false，active 时为 null |
| `transcript_status` | varchar(16) | SDK 同步的 `available` / `missing` / `corrupt` 状态，不替代业务 lifecycle |
| `delete_started_at` | timestamptz nullable | 首次进入 deleting 的时间 |
| `delete_last_error` | varchar(512) nullable | Transcript 文件删除失败的脱敏诊断；重试成功后随 Catalog 行删除 |
| `created_by_type/id` | varchar | 审计信息 |
| `last_actor_type/id` | varchar nullable | 最近管理或运行主体，仅审计 |

`deleting` 是物理删除过程中的一致性状态，不是用户可恢复的普通视图。进入该状态后，send、resume、rename、archive、restore、分组变更和 read/unread 全部拒绝；只有 delete 重试可以继续处理。

### 2.1 标题投影

```text
effective_title = custom_title ?? auto_title ?? product_untitled_label
normalized_effective_title = normalize(effective_title)
```

- SDK summary 只更新 `auto_title`，不得覆盖 `custom_title`。
- rename 只写 `custom_title` 并重算投影列。
- MVP 不提供清除用户标题；空白 rename 非法。
- 搜索只查 Catalog，不扫描 Transcript。
- normalize 算法固定版本，至少包含 Unicode 规范化、trim 与大小写折叠；cursor 绑定规范化查询值及算法版本。

### 2.2 约束与索引

```text
CHECK lifecycle IN ('active', 'archived', 'deleting')
CHECK run_status IN ('idle', 'running')
CHECK lifecycle = 'active' OR run_status = 'idle'
CHECK revision >= 1
UNIQUE (tenant_id, app_id, runtime_role, id)
INDEX (tenant_id, app_id, runtime_role, lifecycle, last_activity_at DESC, id DESC)
INDEX (tenant_id, app_id, runtime_role, lifecycle, group_id, last_activity_at DESC, id DESC)
INDEX/TRGM (tenant_id, app_id, runtime_role, lifecycle, normalized_effective_title)
```

`group_id` 必须引用同一 `tenant_id + app_id + runtime_role` 的 group。可采用包含 scope 列的复合外键，或由 repository 在事务中锁定并校验；不能只按裸 group ID 关联。

所有查询和 mutation 必须显式携带 `tenant_id + app_id + runtime_role + id`，不能先裸查 ID 再事后授权。

## 3. `agent_session_groups`

Session Group 是 App + runtime role 范围内共享的组织结构。建议字段：

| 字段 | 类型 | 约束与语义 |
|---|---|---|
| `id` | UUID | Group ID |
| `tenant_id` | UUID | 必填，授权边界组成部分 |
| `app_id` | UUID | 必填，授权边界组成部分 |
| `runtime_role` | varchar(16) | `preview` / `published` |
| `name` | varchar(100) | trim 后非空；同 scope 内名称唯一性按产品策略校验 |
| `revision` | bigint | 从 1 开始；rename 成功后递增 |
| `created_at` / `updated_at` | timestamptz | 审计时间 |
| `created_by_type/id` | varchar | 创建主体审计 |
| `last_actor_type/id` | varchar nullable | 最近 mutation 主体审计 |

建议约束和索引：

```text
CHECK revision >= 1
UNIQUE (tenant_id, app_id, runtime_role, id)
UNIQUE (tenant_id, app_id, runtime_role, normalized_name)
INDEX (tenant_id, app_id, runtime_role, created_at, id)
```

特殊视图不落 group 行：

- `group_id IS NULL` 表示 **Ungrouped**；不得创建名为 Ungrouped 的系统 group 代替 null。
- **Archived 是 `lifecycle=archived` 的状态视图，不是普通 group**；archive 必须原子清空 `group_id`，restore 后固定进入 Ungrouped，不恢复原分组。
- `collapsed` 若仅代表个人 UI 偏好，不写入共享 group 表。MVP 不提供服务端个人偏好存储；前端可使用本地状态。未来若需跨设备同步，应另建 user-scoped preference，不得污染 App 共享分组。

### 3.1 未读语义

- `unread` 是 Session Catalog 的业务状态，不从 SDK Transcript 推导；`list_sessions` 同步不得覆盖它。
- 当前 App + role 内所有合法主体共享同一 Session 视图，因此 read/unread 也是共享状态；任一主体 mark-read 或 mark-unread 后，同 scope 其他主体看到相同结果。
- `created_by`、`last_actor` 继续仅用于审计，不得据此拆分用户级未读状态或授权。
- 打开并成功读取详情后调用 mark-read；读取失败不得清除未读。用户可通过 mark-unread 恢复未读状态。两者均使用 Session revision CAS。

## 4. 排序与稳定分页

### 4.1 活动列表

跨 group 的搜索/活动列表固定按 `(last_activity_at DESC, id DESC)` keyset 分页：

```sql
WHERE lifecycle = :lifecycle
  AND (last_activity_at, id) < (:cursor_last_activity_at, :cursor_id)
ORDER BY last_activity_at DESC, id DESC
LIMIT :limit_plus_one
```

cursor 至少绑定版本、scope、lifecycle、group filter、规范化搜索条件和排序边界。并发活动可能令记录移动到首页；cursor 保证确定性边界，不承诺快照。

### 4.2 分组视图

- groups 按稳定的创建顺序返回；每项携带由 Catalog 同一 scope 聚合得到的 active `session_count`。
- 分组内 Session 仍按 `(last_activity_at DESC, id DESC)` 返回。
- 列表/分区元数据的 `active_count`、`ungrouped_count`、`archived_count`（以及需要时的 `deleting_count`）均由 PostgreSQL Catalog 按同一可信 scope 权威聚合，不由当前分页 items 长度推算，也不查询 Transcript 或 Runtime。
- 本期没有 group/session reorder API 或持久化排序语义；折叠仅为 UI 本地偏好。

## 5. Revision CAS

`revision` 是 Catalog 与 Group 管理 mutation 的唯一并发控制：

```sql
UPDATE agent_sessions
SET ..., revision = revision + 1, updated_at = now()
WHERE tenant_id = :tenant_id
  AND app_id = :app_id
  AND runtime_role = :runtime_role
  AND id = :id
  AND revision = :expected_revision
```

rename、archive、restore、Add/Remove group、mark-read、mark-unread、send 的运行占用/释放和 delete 首次转换为 deleting 都使用 Session revision CAS。group rename/delete 使用 Group revision CAS。零行更新返回对应 version conflict。不存在 generation、mutation fence 或外部 Run State Port。

send 在执行前以调用方读到的 `revision` 做 CAS：仅允许 `lifecycle=active AND run_status=idle` 原子更新为 `run_status=running, revision=revision+1`；CAS 成功后才向 Runtime 投递。运行以成功、失败、取消或超时结束时，按 `id + run_status=running + run_token` 条件回 `idle` 并递增 revision；无关的 read/unread、标题或 SDK metadata revision 更新不得阻止持有正确 run_token 的终态释放。delete 仅允许从 `lifecycle=archived AND run_status=idle` CAS 为 `lifecycle=deleting`；若为 running 则返回 `session_busy`。进入 deleting 后 send 必然拒绝。

`last_activity_at` 使用 `GREATEST(last_activity_at, event_time)`；浏览和纯管理 mutation 不冒充运行活动。

## 6. 物理删除与一致性

MVP delete 的目标只有两项：

1. 物理删除唯一 Claude Transcript；
2. 物理删除 `agent_sessions` Catalog 行。

**绝不删除 Workspace，也绝不复制、备份、镜像或重写 Transcript。** 删除只依据 Catalog 内的 `run_status`，不查询外部运行状态；`running` 返回 `session_busy`。

删除协议：

1. 在事务内按可信 scope 锁定 Session，校验 `expected_revision`、lifecycle 和 `run_status=idle`。
2. 以 revision CAS 将 lifecycle 原子改为 `deleting`，设置 `delete_started_at` 并递增 revision；`running` 或 CAS 失败均不得开始物理删除。
3. 提交后删除该 Session 唯一 Transcript 文件。此操作内部必须支持“不存在即成功”，用于已进入 deleting 的恢复重试。
4. Transcript 删除成功或已不存在后，在新事务中物理删除 Catalog 行。
5. 文件删除失败时保留 `deleting` 行，写入脱敏 `delete_last_error`，返回 `session_delete_pending`；新 send 因 deleting 被拒绝。
6. 重试 delete 仅在 Catalog 行仍为 deleting 时继续第 3 步，不重新创建或复制 Transcript。若文件已删而 Catalog 删除失败，后续重试把文件不存在视为成功并继续删 Catalog。
7. Catalog 行物理删除后，不保留删除墓碑或幂等记录；任何后续 DELETE 统一返回 404 `session_not_found`，不承诺幂等 204。

PG 与文件系统无法组成分布式事务，因此 `deleting` 是唯一恢复点。后台清理器可重试长时间停留的 deleting 记录，但必须复用同一删除用例和 scope 校验。

## 7. Archive、Restore、自动归档与 Group

```text
active --archive(expected_revision)--> archived
archived --restore(expected_revision)--> active
archived --delete(expected_revision)--> deleting --> 物理消失
```

- archive/restore 只更新 Catalog，不删除 Transcript、不修改 Workspace。
- archive 仅允许 `run_status=idle`，并在同一 CAS 中将 `group_id` 清空；Archived 由 status filter 展示。
- restore 将 archived 改为 active，`group_id` 保持 null，因此进入 Ungrouped。
- archived Session 不可 send 或变更分组，但允许 read/unread、restore 或从 Archived 入口物理 delete。
- deleting Session 只允许 delete 重试。
- group 仅允许在没有任何引用 Session 的情况下物理删除；否则返回 `session_group_not_empty`。由于 archive 已清空 group_id，archived Session 不会继续引用 group。
- 自动归档任务以 `last_activity_at < now() - interval '14 days'` 选取候选，并通过单条 CAS 仅执行 `active + idle → archived`，同时设置 `archived_at`、清空 `group_id`、设置 `auto_archived=true` 并递增 revision；running/deleting 必须跳过。
- 手动 archive 与自动归档使用相同状态变更规则，但设置 `auto_archived=false`；restore 清空 `auto_archived` 并进入 Ungrouped。
- `New group from session` 在一个 PG 事务中创建 group 并把指定 active、idle Session 移入该组；任一校验或 CAS 失败则全部回滚。
- `Add to group` 写入可信同 scope `group_id`；`Remove from group` 写入 null。顶部 create 默认 `group_id=null`，仅组内 create 可接受经服务端 scope 校验的可信 `group_id`。

## 8. SDK 同步边界

SDK `list_sessions` 同步只负责：确认 Transcript Session 存在、同步 SDK `last_modified` 到 Catalog `last_activity_at`、更新 `auto_title`，以及记录 Transcript 可读/缺失/损坏等状态。SDK 没有业务 `lifecycle`、`run_status`、group 或 unread；Catalog 是 group/archive/unread 的唯一权威，平台 send CAS 是 `run_status` 的唯一权威。同步不得复活 archived/deleting Session，不得清空 group/unread，不得覆盖 `custom_title`。

## 9. 迁移与验证

实施顺序：建 `agent_sessions` 与索引 → 建 `agent_session_groups` 与 group 外键/索引 → 公共路径统一使用 SDK Session ID → 切换 PG-only 列表与管理 mutation → 接入 group 与 delete。

既有数据只有在能证明 `tenant_id + app_id + runtime_role` 且能取得真实 SDK Session ID 时才登记 Catalog。不得生成另一套平台 UUID，不迁移旧 Dify Message 正文。

必须验证：

- 平台 ID 与 SDK Session ID 完全相同，且不存在 binding/generation 表或字段；
- active/archived/deleting、idle/running 状态和 revision CAS 并发竞争；
- `(last_activity_at,id)` 稳定分页及搜索/group filter 绑定；
- Ungrouped=null、Archived=status view、archive 清空 group_id、restore 进入 Ungrouped；
- group 创建/重命名/空组删除、组内创建 Session、New group from session 事务原子性、Add/Remove group 与跨 scope 拒绝；
- send 以 revision CAS 完成 idle→running，结束 CAS 回 idle；delete 仅可从 idle CAS 到 deleting，之后新 send 必定拒绝；
- Transcript 文件删除失败保留 deleting 且可重试；文件已不存在时重试可收敛；物理删除后重复 DELETE 返回 404 `session_not_found`；
- delete 不触碰 Workspace，不创建 Transcript 副本；
- Claude Transcript 是唯一消息源，Catalog 和旧消息表均不保存消息正文。