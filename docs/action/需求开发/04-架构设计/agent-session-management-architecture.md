> 状态: 已确认 | 日期: 2026-09-20

# Agent Session Management 架构设计

## 关联文档

- PRD: [agent-session-management](../02-PRD/agent-session-management.md)
- 数据 TRD: [agent-session-management-data](../03-TRD/agent-session-management-data.md)
- 后端 TRD: [agent-session-management-backend](../03-TRD/agent-session-management-backend.md)
- 接口与数据契约: [agent-session-management-api](../05-接口与数据契约/agent-session-management-api.md)
- 决策记录: [agent-session-management-decisions](../10-决策记录/agent-session-management-decisions.md)
- App Runtime 架构: [claude-agent-sdk-client-migration-app-runtime-architecture](./claude-agent-sdk-client-migration-app-runtime-architecture.md)
- Workspace 架构契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)

## 1. 架构结论

Session Management 是控制面的授权、展示和管理能力，不是另一套消息存储。Claude Agent SDK 不支持原生 Group，平台以 `agent_sessions` 维护轻量 Catalog，以 PostgreSQL `agent_session_groups` 维护 App + runtime role 范围的共享分组；**平台 Session ID 就是 Claude Agent SDK Session ID**。

MVP 不建立 binding 表或 generation 映射。Claude Transcript 是全项目唯一消息源，不建立任何第二份 Transcript 存储、数据库恢复副本或分片校验结构。Workspace 独立于 Session 删除。

## 2. 分层与依赖方向

```text
Web / Console / Service API
        │ 可信认证上下文 + session_id
        v
SessionManagementFacade ─────> Session Catalog Port ──> PostgreSQL
        │                            ├─ lifecycle/run_status/revision
        │                            └─ title/group/sort/delete state
        └─────────────────────> Transcript Port ──────> 唯一 Claude Transcript

SessionRuntimeFacade ─────────> Catalog active 校验
        │                       （直接使用同一 session_id）
        v
Claude Agent SDK / Runtime

WorkspaceFacade ──────────────> Workspace Port ───────> tenant/app/role 文件根
```

内层用例只依赖 Port；SQL、Claude SDK、文件系统、运行控制和 HTTP 都是外层 adapter。Catalog 是所有公共 Session 路径的授权与 lifecycle 入口。

## 3. 三类事实与明确边界

### 3.1 Catalog 与 Group

Catalog 回答“Session 属于哪个 tenant/App/role、处于何种 lifecycle/run_status、展示什么标题、属于哪个分组、是否未读、当前 revision 是什么”。Group 回答“App + role 下有哪些共享分组”；Group `session_count` 及 active/ungrouped/archived 分区计数均由 Catalog 权威聚合。Catalog 是 group/archive/unread 的业务权威，平台 send CAS 是 run_status 权威。

Catalog/Group 不保存消息正文、Workspace 文件、App 配置、发布快照、凭据、模型或 runtime override。

### 3.2 Claude Transcript

Claude Transcript 回答“完整对话是什么、如何 resume”，并且是唯一消息事实源。业务代码通过稳定 Transcript adapter 读取或删除，不解析其他消息库来补内容。

明确禁止：

- `Conversation` / `Message` 成为 Claude Session 消息源；
- 第二份 Transcript 存储或数据库恢复路径；
- Transcript opaque payload、分片、清单或校验副本；
- 从 Catalog、Workspace 或旧消息表拼装伪 Transcript；
- 为删除可靠性复制 Transcript。

### 3.3 Workspace

Workspace 回答“Agent 当前可见哪些文件”，identity 固定为：

```text
tenant_id + app_id + runtime_role
```

rename、archive、restore、分组变更、read/unread 和物理删除 Session 均不修改 Workspace。

## 4. 身份与授权

```text
SessionResourceKey = tenant_id + app_id + runtime_role + session_id
TranscriptKey      = session_id
GroupResourceKey   = tenant_id + app_id + runtime_role + group_id
WorkspaceKey       = tenant_id + app_id + runtime_role
SessionConcurrency = session_id + revision
GroupConcurrency   = group_id + revision
AuditActor         = actor_type + actor_id（非资源键）
```

- `session_id` 同时是平台 ID 和 SDK Session ID，但外部 ID 仍不能替代 scope 授权。
- tenant/app/role 从可信 surface 和 owner chain 解析，客户端不得覆盖。
- Preview 与 Published 隔离；actor 仅用于审计，不形成 Session 私有 ownership。
- revision 是管理 mutation 的唯一并发 token；不存在 binding generation。
- 宿主路径、Node URL 和内部文件定位不得出现在公共错误详情。

## 5. 生命周期与并发

```text
active --archive(revision CAS)--> archived
archived --restore(revision CAS)--> active
archived --delete(revision CAS)--> deleting --> 物理消失
```

### 5.1 Archive / Restore

archive/restore 只更新 Catalog，不修改 Transcript 或 Workspace。archive 仅允许 idle，并在 lifecycle CAS 中清空 `group_id`；restore 后 `group_id` 保持 null，因此固定进入 Ungrouped。archived 禁止变更分组。

### 5.2 Send 与 Delete

并发模型保持最小：Catalog lifecycle + `run_status` + revision CAS。

1. send 携带读取到的 revision，仅当 `lifecycle=active AND run_status=idle` 时 CAS 为 running；成功后才向 Runtime 投递输入。
2. run 无论成功、失败、取消或超时，均按 `id + run_status=running + run_token` 条件回 idle；无关管理 revision 更新不得阻止正确 run 的终态释放。
3. delete 仅当 `run_status=idle` 时，以 revision CAS 原子改为 deleting；running 返回 `session_busy`。
4. deleting 提交后，新 send 无法完成 active+idle CAS，不会向 Runtime 投递输入。
5. 不查询任何外部运行状态，也不引入 mutation fence、active-run lease、binding generation 或跨系统锁。

send 与 delete 竞争同一 Catalog revision，因此只有一个 CAS 能成功。实现和测试需覆盖“delete 先提交”“send 先占用”以及 run 结束释放三种顺序。

## 6. 物理删除一致性

PG 与 Transcript 文件删除无法共享事务，`deleting` 是唯一恢复状态：

```text
Catalog active/archived
       │ revision CAS + run_status=idle
       v
Catalog deleting ── delete unique Transcript ──> delete Catalog row
       │                     │
       │ file failure        │ file absent = success
       └──── retain deleting ┴──── retry same operation
```

不变量：

- 先提交 deleting，后删除 Transcript；
- deleting 禁止所有新运行和普通管理 mutation；
- 对仍存在的 deleting 行，Transcript 删除恢复步骤把文件不存在视为成功；
- 文件失败时保留 Catalog deleting，供 API 或后台重试；
- 文件已删、Catalog 未删时，重试继续收敛；
- Catalog 行物理删除后不保留墓碑；重复 DELETE 统一返回 404 `session_not_found`，不承诺幂等 204；
- 删除不触碰 Workspace；
- 任何阶段都不复制、备份或重建 Transcript。

## 7. Session Group 模型

Session Group 是 `tenant + app + runtime_role` 范围内共享实体，包含 `name` 和 `revision`。

- Session `group_id nullable`；null 表示 **Ungrouped**。
- **Archived 是 lifecycle 视图，不是普通组**；归档清空 group_id，恢复后进入 Ungrouped。
- group 仅允许在没有任何 Session 引用时删除；archive 后的 Session 不再引用原 group。
- move 只允许 active Session 放入同 scope group 或 Ungrouped；archived 禁止 move。
- `New group from session` 在单个 PG 事务内创建组并移动 active、idle Session；Add/Remove group 以 Session revision CAS 更新 `group_id`。
- 顶部 create 固定进入 Ungrouped；组内 create 仅接受服务端校验为同 scope 的可信 `group_id`。
- 本期不提供 group/session reorder；`collapsed` 是 UI 本地偏好，不写共享 group 表。

## 8. 标题、排序与分页

```text
auto_title nullable
custom_title nullable
effective_title = custom_title ?? auto_title ?? product default
normalized_effective_title = normalize(effective_title)
```

SDK metadata 只更新 `auto_title`，rename 只写 `custom_title`。列表与搜索只查 Catalog。

- 活动列表按 `(last_activity_at DESC,id DESC)` keyset pagination。
- group 按稳定创建顺序返回，每项返回 active `session_count`。
- 分组内 Session 按 `(last_activity_at DESC,id DESC)`。
- active、Ungrouped、Archived 分区返回由 Catalog 同 scope 聚合的 `active_count`、`ungrouped_count`、`archived_count`，不从分页结果推算。
- cursor 绑定 scope、status、group、规范化 query、排序边界和版本。
- 实时 mutation 可能移动记录；stable cursor 保证边界确定性，不保证快照。

## 9. 未读、SDK 同步与自动归档

- `unread` 是 per-session Catalog 字段。由于 App + role 是共享视图，read/unread 对同 scope 主体共享；actor 仍仅用于审计。
- 详情成功读取后 mark-read；读取失败不清除。菜单可显式 mark-unread，两者使用 Session revision CAS。
- SDK `list_sessions` 同步只负责存在性、`last_modified`、自动标题与 Transcript 状态。SDK 没有业务 status/group/unread，不得覆盖 Catalog lifecycle、run_status、group_id、unread 或 custom_title。
- 自动归档定时任务以 `last_activity_at` 超过 14 天为条件，仅 CAS `active + idle → archived`，清空 group 并标记 `auto_archived=true`；running/deleting 跳过。手动 archive 同规则但 `auto_archived=false`，restore 回 Ungrouped。

## 10. 公共路径约束

公共 URL 的 `{session_id}` 可直接交给 SDK，但必须先经过 Catalog：

- send / continue：校验 active；
- events / reconnect：校验 scope 与既有 run 关系；
- stop / cancel：校验 scope；
- HITL：校验 active 和 run 关系；
- set-model：校验 active，结果不写 Catalog；
- attachments：校验 scope/active，文件仍走 Workspace/附件边界；
- detail/history：active 后读取唯一 Transcript；
- terminal/activity 回写：只更新仍 active 的 Catalog。

PG/Catalog 不可用时不得绕过 Catalog 直读 Transcript。Runtime 不可用不影响 PG-only list、rename、restore 与 group 查询。

## 11. 配置与模型语义

配置和 model 不进入 Session Catalog。create/resume/run 按 App + runtime role 获取最新有效配置。Published Session 不绑定历史版本；发布后旧 Session 后续运行静默使用最新发布配置。

runtime model override 属于运行态，不由 Catalog 恢复；本需求不改变其生命周期。

## 12. 兼容与迁移

- 旧裸数组 endpoint 可保持形状，但内部只读 Catalog 第一页，不直接枚举旧 Message。
- 只有能证明 `tenant + app + role` 且具备真实 SDK Session ID 的现有 Transcript 才登记 Catalog。
- 登记时直接以 SDK Session ID 作为 `agent_sessions.id`，不生成平台 UUID。
- orphan Transcript 不显示、不猜归属。
- `Conversation`、`Message`、`AgentRuntimeSession` 不是 Catalog 或 Transcript 数据源。

## 13. 可观测性与安全

指标覆盖 Catalog latency、revision conflict、send lifecycle rejection、group conflict、自动归档处理/跳过、unread mutation、delete busy、deleting age、Transcript delete retry 和永久失败。日志与审计可记录 scope、session/group ID、revision、actor、动作和结果，不记录消息正文、工具数据、Workspace 内容、宿主路径或凭据。

## 14. 架构不变量

1. 平台 Session ID 等于 SDK Session ID；MVP 无 binding 表和 generation。
2. Claude Transcript 是全项目唯一消息源；无第二存储、数据库恢复副本或分片校验结构。
3. Catalog lifecycle 只有 active、archived、deleting，run_status 只有 idle、running；revision 协调管理与运行并发。
4. send 以 revision CAS 完成 idle→running，结束 CAS 回 idle；delete 仅能从 idle CAS 到 deleting，之后所有新 send 拒绝。
5. 不查询外部 Run State Port，不使用 mutation fence 或 active-run lease 复杂方案。
6. delete 只物理删除 Catalog 与唯一 Transcript，不删除 Workspace、不复制 Transcript、不保留墓碑；物理删除后重复 DELETE 为 404。
7. group 为 App + role 共享实体；Ungrouped=null，Archived=status view；archive 清空 group_id，restore 进入 Ungrouped，archived 禁止 move。
8. collapsed 个人偏好不持久化为共享 group 状态。
9. stable cursor 绑定查询条件与 scope；标题搜索不读 Transcript。
10. 配置/model 不进入 Catalog；resume 使用 App + role 最新有效配置。