> 状态: 已确认 | 日期: 2026-09-20

# Agent Session Management — 后端 TRD

## 关联文档

- PRD: [agent-session-management](../02-PRD/agent-session-management.md)
- 数据 TRD: [agent-session-management-data](./agent-session-management-data.md)
- 架构设计: [agent-session-management-architecture](../04-架构设计/agent-session-management-architecture.md)
- 接口与数据契约: [agent-session-management-api](../05-接口与数据契约/agent-session-management-api.md)
- 决策记录: [agent-session-management-decisions](../10-决策记录/agent-session-management-decisions.md)
- 现有 Session 历史 TRD: [agent-session-history-backend](./agent-session-history-backend.md)

## 1. 概述

本期以轻量 Catalog 管理 Session 身份、生命周期、标题、分组、未读和删除一致性；Claude Transcript 是全项目唯一消息源。**平台 Session ID 等于 SDK Session ID**，MVP 不引入 binding 表、generation 映射或任何第二份 Transcript 存储。

范围包含 create、list、detail/history、rename、read/unread、自动与手动 archive、restore、delete，以及严格匹配菜单的 Group 创建、组内创建 Session、重命名、仅空组删除、New group from session、Add/Remove group。Claude Agent SDK 不支持原生 Group，全部分组语义由 PostgreSQL Catalog 提供；现有 send/continue 等运行入口接入 Catalog lifecycle 校验。

## 2. 模块边界

建议结构：

```text
api/core/agent_sdk/application/session_management/
├── contracts.py       # Session/Group DTO、cursor、revision
├── errors.py          # 领域错误
├── ports.py           # CatalogRepository、GroupRepository、TranscriptGateway
└── facade.py          # session/group 用例、运行 CAS 与删除编排

api/core/agent_sdk/adapters/
├── sqlalchemy_agent_session_catalog.py
├── sqlalchemy_agent_session_groups.py
└── claude_transcript_gateway.py

api/services/agent_session_management_composition.py
api/controllers/console/agent/preview_sessions.py
api/controllers/web/agent_sessions.py
```

内层用例只依赖 Port；SQL、Claude SDK/Transcript 文件、运行控制和 HTTP 属于外层 adapter。Controller 只做认证、参数转换、ETag 与错误映射，不承担业务状态判断。

## 3. 核心状态与并发模型

```text
active --archive--> archived
archived --restore--> active
archived --delete--> deleting --> 物理消失
```

- `revision` 是 Session、运行占用和 Group mutation 的统一乐观锁。
- Catalog `run_status` 只有 `idle/running`；不存在 binding generation、mutation fence、active-run lease 或外部 Run State Port。
- send/continue 在接收输入前以调用方 revision 做 CAS，仅允许 `active + idle → active + running`；CAS 成功后才执行。运行成功、失败、取消或超时结束时，无论管理 revision 是否因 mark-read/metadata 同步变化，都必须按 `id + run_status=running + run_token` 条件释放为 idle；`run_token` 是本次运行的内部占用令牌，不是第二套 Session 版本。
- delete 仅允许以 revision CAS 将 `archived + idle → deleting + idle`；active 返回 `session_not_archived`，running 返回 `session_busy`。事务提交后，所有新 send 都因 lifecycle 非 active 被拒绝。
- 不查询外部运行状态；运行互斥完全由 Catalog CAS 判定。

## 4. Session 用例

### 4.1 Create

1. Controller 从认证上下文构造可信 `tenant_id + app_id + agent_id + runtime_role`。
2. 通过 Claude SDK 创建 Session，取得 SDK Session ID。
3. 使用该 ID 创建 lifecycle=`active`、run_status=`idle`、unread=`false`、revision=1 的 Catalog 行；公共 `session_id` 与 SDK ID 相同。顶部 create 固定 `group_id=null`；只有从可信组上下文发起的组内 create 才可携带 `group_id`，服务端必须按同一 tenant/App/role 重新校验。
4. 若 Catalog 写入失败，按创建流程的既有补偿策略删除尚未使用的 Transcript；不得复制 Transcript 或生成替代平台 ID。

### 4.2 List

列表严格 PG-only：按 lifecycle、group、unread 和规范化标题过滤。活动及分组内列表均按 `(last_activity_at DESC,id DESC)` keyset 分页；group 按稳定创建顺序返回。每个 Group 返回 active `session_count`，列表/分区同时返回同一 scope 的权威 `active_count`、`ungrouped_count`、`archived_count`；这些计数由 Catalog 聚合，不从当前页推算。禁止启动容器、枚举 Transcript 或做旧 Message merge。Catalog 不可用时返回 503，不降级为空列表。

### 4.3 Detail / History

1. 按 `tenant + app + runtime_role + session_id` 查询 Catalog；scope 不匹配统一 Not Found。
2. archived 返回 `session_archived`；deleting 返回 `session_delete_pending`。
3. 直接使用同一个 `session_id` 读取 Claude Transcript，不经过 binding 转换。
4. 复用现有消息投影边界将 Transcript 转为 API view。
5. Transcript 缺失、损坏或格式不兼容返回稳定错误，不能用 Catalog、Workspace 或旧 Message 表拼装内容。
6. 只有详情成功读取后才执行 mark-read（可由详情接口在同一成功路径自动更新，或由客户端调用显式 mark-read 端点）；读取失败不得清除 unread。

### 4.4 Rename

rename 是 PG-only mutation：校验标题后写 `custom_title`，重算投影，更新审计并递增 revision。不调用 Runtime 或 Transcript。SDK metadata 只能更新 `auto_title`。

### 4.5 Archive / Restore

- archive 仅允许 idle，以 revision CAS 将 `active → archived`，记录 `archived_at`，并在同一写入中清空 `group_id`；running 返回 `session_busy`。
- restore 以 revision CAS 将 `archived → active`，清空 `archived_at`，`group_id` 保持 null，因此进入 Ungrouped。
- 二者不删除 Transcript、不修改 Workspace；归档不保留原 group 归属。
- 重复 archive/restore 可返回当前权威结果；过期 revision 仍优先返回冲突。

### 4.6 Read / Unread

mark-read 与 mark-unread 是 PG-only Session revision CAS，分别设置 `unread=false/true`。App + role 是共享视图，因此状态对该 scope 内所有合法主体共享；actor 仅写审计，不能形成个人未读副本。archived 可标记未读/已读用于 Archived 列表，deleting 拒绝。

### 4.7 自动归档

定时任务按 `last_activity_at` 扫描超过 14 天未活动的候选，只通过 CAS 把 `active + idle` 转为 archived，同时清空 group、设置 `archived_at` 和 `auto_archived=true`。running/deleting 跳过，不等待、不强制终止。手动 archive 使用同一规则但 `auto_archived=false`；restore 进入 Ungrouped 并清空自动归档标记。

### 4.8 Delete

删除是可重试的两阶段收敛流程：

1. 在可信 scope 内锁定 Catalog 行，校验 expected revision、`lifecycle=archived` 与 `run_status=idle`；active 返回 `session_not_archived`，running 返回 `session_busy`。
2. 在 PG 事务内以 revision CAS 把 archived 原子更新为 deleting，设置 `delete_started_at` 并递增 revision；不查询外部运行状态。
3. 事务提交后调用 `TranscriptGateway.delete(session_id)`；对已进入 deleting 的恢复重试，文件不存在必须视为成功。
4. Transcript 删除成功后物理删除 Catalog 行。
5. Transcript 文件删除失败时保留 deleting 状态并记录脱敏错误，返回 `session_delete_pending`；重试 DELETE 继续删除同一个 Transcript，不创建副本。
6. 若 Transcript 已删但 Catalog 删除失败，重试通过“文件不存在即成功”继续删除 Catalog。
7. Catalog 行物理删除后不保留墓碑或幂等记录；重复 DELETE 与随机/跨 scope ID 一律返回 404 `session_not_found`，不承诺幂等 204。

删除不删除、清空或迁移 Workspace。后台清理任务可以重试 deleting 行，但必须复用相同用例，不得另写旁路逻辑。

## 5. Session Group 用例

### 5.1 List / Create / Rename

- group scope 固定为 `tenant_id + app_id + runtime_role`，因为 SDK 不支持原生 Group。
- list 按稳定创建顺序返回共享分组，每项包含权威 active `session_count`；同一响应返回 `active_count`、`ungrouped_count`、`archived_count` 等 Catalog 聚合计数。Ungrouped 和 Archived 是虚拟视图，不在表中。
- create 校验名称并以 revision=1 创建；组内 create Session 可在服务端校验 group scope 后直接写入该 group。
- rename 使用 Group revision CAS。
- `collapsed` 是个人 UI 本地偏好，不持久化到共享 group；MVP 不提供服务端 collapsed 字段。

### 5.2 Delete Group

在事务内锁定 group 并检查 Session 引用。仅空组可物理删除；非空返回 `session_group_not_empty`。不得自动移动成员到 Ungrouped。archive 已原子清空 `group_id`，因此 archived Session 不会保留 group 引用。

### 5.3 New Group from Session / Add / Remove Group

- `New group from session` 在一个 PG 事务内校验 active、idle Session revision，创建 group，并把该 Session 的 `group_id` 指向新组；任一步失败整体回滚。
- `Add to group` 只接受服务端按可信 scope 校验后的 group ID；`Remove from group` 将 `group_id` 设为 null。
- Session 必须为 `status=active` 且 `run_status=idle`；running 返回 `session_busy`，archived 和 deleting 均拒绝。
- archive 清空 group_id；restore 固定进入 Ungrouped。
- 本期不提供 group reorder 或 session reorder；菜单没有该能力，折叠仅保存在 UI 本地。

## 6. 所有运行路径的 Session ID 与 lifecycle

公共 `{session_id}` 与 SDK Session ID 相同，但仍必须先经过 Catalog 授权和状态校验：

| 路径 | Catalog 约束 |
|---|---|
| send / continue | 必须携带 revision，以 CAS 抢占 `active + idle → running`；archived/deleting/running 或 revision 冲突均在向 Runtime 发输入前拒绝，结束时 CAS 回 idle |
| events / reconnect | 先校验 scope；允许既有 run 完成事件读取，但不得为 deleting 创建新运行 |
| stop / cancel | 先校验 scope，再使用相同 session_id 调用控制面 |
| HITL interaction | 先校验 Session 与 run 关系；deleting 不接受新 interaction |
| set-model | 先校验 active；结果仍属于 Runtime，不写 Catalog |
| attachments | 先校验 scope 与 active；文件仍遵循 Workspace/附件边界 |
| history / detail | active 时读取唯一 Claude Transcript |
| activity 回写 | 仅 active Session 使用 `GREATEST` 推进活动时间 |

SDK Session ID 虽与公共 ID 相同，也不能替代 tenant/App/role 条件授权。

SDK `list_sessions` 同步仅投影存在性、`last_modified`、自动标题及 Transcript 状态。SDK 不提供业务 status/group/unread；不得用同步结果覆盖 Catalog 的 lifecycle、run_status、group_id、unread 或 custom_title。

## 7. Workspace、配置与消息边界

Workspace identity 固定为：

```text
tenant_id + app_id + runtime_role
```

rename、archive、restore、分组变更、read/unread 和 delete 均不创建、复制、迁移、删除或清空 Workspace。

Catalog 不保存 App config、published snapshot、provider credential、model selection 或 runtime override。create/resume/run 按 App + runtime role 获取最新有效配置。

Claude Transcript 是唯一消息源：

- 不引入第二份 Transcript 存储或数据库恢复副本；
- 不建立 Transcript 分片、校验或清单表；
- 不复制 Transcript；
- 不从 `Conversation`、`Message`、Catalog 摘要或 Workspace 恢复消息。

## 8. 授权、审计与可用性

资源键：

```text
SessionResourceKey = tenant_id + app_id + runtime_role + session_id
GroupResourceKey   = tenant_id + app_id + runtime_role + group_id
```

- Preview 需要 App 编辑权限；Published 延续 App/API key 信任边界。
- actor 仅用于审计，不形成私有 Session ownership。
- Not Found 必须在读取 Transcript 前完成，避免侧信道。
- PG/Catalog 不可用时不得绕过 Catalog 直接访问 Transcript。
- Runtime 不可用不影响 list、rename、restore、group 查询；send/delete 互斥只由 Catalog `run_status + revision` 决定，不查询外部 Runtime 状态。
- 审计记录 scope、Session/Group ID、动作、revision 与结果，不记录消息正文、工具数据、Workspace 内容或凭据。

## 9. 错误模型

| HTTP | code | 语义 |
|---:|---|---|
| 400 | `invalid_session_cursor` | cursor 无法解码或条件不匹配 |
| 400 | `invalid_session_title` | 标题非法 |
| 400 | `invalid_session_group_name` | group 名称非法 |
| 404 | `session_not_found` | Session 不存在或 scope 不匹配 |
| 404 | `session_group_not_found` | Group 不存在或 scope 不匹配 |
| 409 | `session_version_conflict` | Session revision 冲突 |
| 409 | `session_group_version_conflict` | Group revision 冲突 |
| 409 | `session_archived` | 动作要求 active，但已归档 |
| 409 | `session_delete_pending` | Session 正在删除，只允许重试 DELETE |
| 409 | `session_busy` | Session 正在运行，不能归档或删除 |
| 409 | `session_group_not_empty` | 仅允许删除空组 |
| 409 | `invalid_session_group_name` | 同 scope group 名称冲突或名称非法 |
| 410 | `session_transcript_missing` | Transcript 不存在 |
| 422 | `session_transcript_corrupt` | Transcript 无法解析 |
| 422 | `session_incompatible` | Transcript/SDK 格式不兼容 |
| 503 | `catalog_unavailable` | Catalog/PG 不可用 |
| 503 | `runtime_unavailable` | Runtime 不可用 |
| 503 | `session_delete_pending` | Transcript 文件删除失败，Session 保持 deleting，可重试 |

## 10. 修改清单

| 区域 | 变更 |
|---|---|
| models/migrations | 新增 Session Catalog、Group、索引和 deleting 字段；不新增 binding/fallback 表 |
| application | 新增 Session/Group 用例、cursor、revision CAS 和删除编排 |
| access adapter | 用持久 Catalog scope 校验替换过渡 ownership |
| runtime facade | send 等入口统一做 active 校验，直接使用同一 Session ID |
| controllers | 新增分页管理、read/unread、group 菜单动作、archive/restore/delete surface |
| transcript adapter | 读取及幂等物理删除唯一 Claude Transcript |
| background task | 14 天自动归档与 deleting 重试；均复用应用用例，不复制或备份 Transcript |

## 11. 验证方式

- application：scope、cursor、标题优先级、read/unread、group 菜单动作、自动归档、状态与 revision 冲突。
- repository：稳定 keyset、group/session 稳定顺序、跨 scope 拒绝、New group from session 事务原子性。
- 并发：send 以 revision CAS 完成 idle→running 并在结束时 CAS 回 idle；delete 仅能从 idle CAS 到 deleting，之后新 send 拒绝；无外部 Run State Port、fence/lease/generation 依赖。
- 删除故障：running 拒绝、文件删除失败可重试、文件已不存在可收敛、Catalog 删除失败可重试；物理删除后重复 DELETE 为 404。
- 边界：delete 不触碰 Workspace、不复制 Transcript；消息只来自 Claude Transcript。
- 路径矩阵：send/events/stop/HITL/set-model/attachments/history 均先经 Catalog scope 与 lifecycle 校验。

不启动长服务；后续实现按根目录规范运行定向 unit tests，integration 由 CI 或明确验收阶段执行。