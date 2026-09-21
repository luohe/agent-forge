> 状态: 已确认 | 日期: 2026-09-20

# Agent Session 管理 PRD

## 关联文档

- 需求来源: [Agent Session 管理](../01-需求池/agent-session-management.md)
- 总体路线: [AgentForge 开发路线图](../00-总体规划/roadmap.md)
- 交互与流程: [Agent Session 管理交互与流程](../06-交互与流程/agent-session-management.md)
- 决策记录: [Agent Session 管理决策记录](../10-决策记录/agent-session-management-decisions.md)
- Session 历史投影: [agent-session-history](./agent-session-history.md)
- Service API: [agent-service-api](./agent-service-api.md)
- Workspace 文件: [agent-workspace-files](./agent-workspace-files.md)

## 1. 背景

Agent Runtime 已围绕 Claude Session 建立 Preview 与 Published 两套入口。当前列表由 Runtime 读取 Claude Transcript，详情也从同一 Transcript 投影消息；这一方式适合恢复上下文，却不适合承担稳定分页、用户标题、分组、归档、删除状态和审计元数据。

本需求增加独立、轻量的 Session Catalog 作为管理投影。Catalog 只支持查询、组织、状态、并发和审计；Claude Transcript 是全项目唯一消息存储。MVP 中平台 Session ID 与 Claude SDK Session ID 不做解耦，直接使用同一个 ID。

## 2. 目标

1. 用户能在大量 Session 中稳定翻页、按标题检索并按组管理。
2. 用户能修改标题，归档、查看归档项、恢复，以及永久删除不再需要的 Session。
3. Preview 与 Published 使用一致的管理语义，并严格按 App + `runtime_role` 隔离。
4. 保持单一消息事实源：所有消息、工具事件和恢复上下文只存在于 Claude Transcript。
5. 以 Catalog 状态、`revision` 和 CAS 解决发送/删除竞态，不引入额外协调系统。
6. 列表和管理失败必须明确呈现，不能把错误伪装为空列表。

## 3. 用户与授权模型

### 3.1 可见性边界

Session 和分组的可见性、管理授权由服务端解析出的可信边界决定：

```text
tenant owner chain + app_id + runtime_role
```

产品可见性键为 **App + `runtime_role`**，tenant 归属用于阻止跨租户解析 App。客户端不得自行指定另一个 App、tenant、Node、容器或 role 扩大范围。

- Preview 请求固定进入 `runtime_role=preview`；
- Published Web 与 Service API 请求固定进入 `runtime_role=published`；
- 同一 App 的 Preview Session/分组不得出现在 Published，反之亦然；
- 同一边界内，具备该 surface 访问权的主体可查看并管理全部 Session 与自定义组；
- 不允许跨 App 或跨 role 移动 Session。

### 3.2 审计身份

- `created_by`：记录 Session 或自定义组的创建主体；
- `last_actor`：记录最近执行 rename、分组、archive、restore、delete 或驱动 Session 的主体；
- 审计身份包含主体类型与主体 ID；
- 审计字段不参与列表过滤、详情授权或管理动作授权；
- 物理删除后保留平台既有不可变审计事件，但审计事件不得包含消息正文，也不得成为可恢复 Session 或消息的副本。

### 3.3 Service API

API Key 是 App 级完全信任边界。`user` / EndUser 用于来源识别、日志、统计、限流和 actor 审计，不形成 Session 私有所有权。同一 App 的有效 Key 在 Published 边界内可访问并管理 Session。

## 4. 标识与数据职责

### 4.1 Session ID

MVP 采用一个 `session_id`：平台 API、Catalog 主记录、Claude SDK create/resume 与 Transcript 定位均使用同一值，不增加 platform-to-SDK 映射、别名或双 ID。

未来只有在跨运行时迁移、外部 ID 暴露约束或 SDK 标识生命周期被证明确有冲突时，才另立需求演进；本期不得预埋双 ID 兼容层。

### 4.2 Session Catalog

Catalog 至少承载：

- `tenant_id`、`app_id`、`runtime_role`、`session_id`；
- 可选用户标题和有效搜索标题；
- `lifecycle_status`：`active`、`archived`、`deleting`；
- `run_status`：`idle`、`running`；
- 可选自定义 `group_id`；
- `created_at`、`updated_at`、`last_activity_at`、`archived_at`；
- `revision`，用于所有管理状态和发送/删除状态转换的 CAS；
- `created_by`、`last_actor`；
- 稳定分页、搜索和计数所需索引。

Catalog 不保存消息、工具调用结果、上下文、配置或模型快照。Catalog 的 Session 唯一性必须覆盖 App + role + Session。

Session 状态按来源分层：

- Claude Agent SDK 只提供 Session 存在性、`last_modified`、标题、tag 等可用 metadata，不提供 Group、archive、unread 等平台业务状态；
- Catalog 从 SDK/Transcript 同步 `last_activity_at`、未被用户 rename 覆盖的有效标题，以及 Transcript availability；
- `run_status` 只由平台运行链在 Run 开始与终态时维护，不从 SDK metadata 推导；
- `group_id`、`lifecycle_status`/archive、unread/read 状态由平台 PostgreSQL Catalog 独立管理，同步不得覆盖。

### 4.3 Group Catalog

Claude Agent SDK 无原生 Group。自定义组由平台 PostgreSQL Group Catalog 实现，位于 App + `runtime_role` 边界内，至少承载组 ID、名称、排序信息、`revision`、创建/更新时间和审计身份。

- Group 菜单只包含 `Start new session in this group`、`New group`、`Rename group`、`Delete group`；
- 支持新建、重命名和删除空组；
- 组名在同一 App + role 内按规范化结果唯一；
- 删除非空组返回明确冲突，不自动移动或删除 Session；
- Session 移动组使用 Session Catalog `revision` 做 CAS；
- `Ungrouped` 和 `Archived Sessions` 是系统分区，不是可写 Group Catalog 记录，不可重命名或删除；
- 顶部 `New session` 创建的 Session 默认 `group_id=null` 并进入 `Ungrouped`；`Start new session in this group` 创建后直接归入目标组；
- active 且无 `group_id` 的 Session 属于 `Ungrouped`；
- archived Session 统一属于 `Archived Sessions`；手动或连续 14 天无活动自动 archive 时都清空自定义 `group_id`，restore 后进入 `Ungrouped`；
- 折叠状态是当前用户的 UI 偏好，不改变共享 Catalog 归属；
- 分区计数由服务端按当前可信 App + role 返回，`Ungrouped` 统计未分组 active Session，`Archived Sessions` 统计全部 archived Session，自定义组统计组内 active Session。

### 4.4 唯一消息事实源

全项目只有一份消息：Claude Transcript。它负责：

- 用户与助手消息正文；
- 工具调用与结果；
- Claude Session 上下文；
- SDK create/resume；
- 历史消息投影。

禁止引入 SessionStore、PostgreSQL fallback、`Conversation` / `Message` 双写、缓存式永久副本、恢复副本或其他消息持久层。Catalog、审计、日志和搜索索引均不得保存可重建完整消息链的内容。Transcript 丢失即消息不可恢复，产品必须明确报错，不能从其他存储兜底。

### 4.5 标题优先级

1. Catalog 中用户 rename 后的标题；
2. Claude Transcript 的 `custom_title` / `summary` 投影；
3. 产品统一的无标题占位。

用户标题一旦设置，不因后续 SDK summary 更新而被覆盖。rename 为空字符串不等同于清除；MVP 不提供“恢复自动标题”。

## 5. 用户故事

- US-1：作为 Preview 编辑者，我可以查看当前 App Preview 下的活动 Session，并稳定加载下一页。
- US-2：作为 Published 用户或 App API 调用方，我可以在 Published 边界内查看和管理同 App Session，而不受创建者身份限制。
- US-3：作为用户，我可以按标题搜索 Session。
- US-4：作为用户，我可以 rename Session，且刷新和 Runtime 重启后仍保留。
- US-5：作为用户，我可以新建、重命名、折叠和删除空组，并把 active Session 移动到自定义组或 `Ungrouped`。
- US-6：作为用户，我可以看到各组、`Ungrouped` 和 `Archived Sessions` 的数量。
- US-7：作为用户，我可以归档 Session，并从 `Archived Sessions` 恢复到 `Ungrouped`。
- US-8：作为用户，我可以永久删除非运行中的 Session，并清楚知道消息不可恢复但共享 Workspace 不受影响。
- US-9：作为用户，我能区分空列表、搜索无结果、权限失败、运行中、版本冲突、Transcript 缺失和服务不可用。
- US-10：作为用户，我可以把 active Session 标记为未读；成功打开或 Resume 后该 Session 自动恢复为已读。
- US-11：作为用户，我看到连续 14 天无活动的 Session 自动进入归档，也可以立即手动归档。

## 6. 功能范围与验收标准

| 编号 | 功能 | 验收标准 |
|---|---|---|
| F-1 | Session 列表 | 仅返回当前 App + role 内对应分区的 Session，不泄漏另一 App 或 role |
| F-2 | 稳定分页 | 使用 `last_activity_at DESC, session_id DESC` 的 keyset cursor；无并发变更时逐页无重复、无遗漏 |
| F-3 | 标题搜索 | 在当前 App + role + 分区内按有效标题做大小写不敏感子串搜索，不搜索消息正文 |
| F-4 | rename | 合法标题写入 Catalog；通过 `If-Match` + revision 防止并发覆盖 |
| F-5 | 自定义组 | 可新建、重命名、删除空组；同边界规范化名称唯一；系统分区不可改名或删除 |
| F-6 | 移动 Session | active Session 可在自定义组与 `Ungrouped` 间移动；CAS 冲突明确返回，不允许移动 archived/deleting/running Session |
| F-7 | 折叠与计数 | UI 可独立折叠各分区；组返回权威 `session_count`，列表返回 `ungrouped_count`、`archived_count` 等权威计数，且与当前 App + role 的实际归属一致 |
| F-8 | archive/restore | 手动 archive 立即生效；连续 14 天无活动自动 archive；两者都进入 `Archived Sessions` 并清除 group；restore 后回到 `Ungrouped`；均不修改 Transcript 或 Workspace |
| F-9 | 物理删除 | 入口仅位于 Archived Session 菜单或归档管理入口；仅 idle Session 可删；确认后删除唯一 Claude Transcript 和 Catalog 记录，不删除共享 Workspace；完成后不可恢复 |
| F-10 | 发送/删除并发 | Catalog 与 DTO 均包含 `run_status=idle|running`；send 仅可从 active+idle 通过 revision CAS 进入 running，delete 仅可从 archived+idle 通过 revision CAS 进入 deleting；先成功者决定结果，全程不查询或依赖外部 Runtime run state |
| F-11 | 单一消息存储 | 创建、发送、历史和 resume 只读写 Claude Transcript；不存在 SessionStore、PG fallback 或任何消息副本 |
| F-12 | ID 一致 | 平台、Catalog、SDK 和 Transcript 使用同一 `session_id`，不存在映射层 |
| F-13 | 明确错误态 | UI/API 区分空态、校验、冲突、运行中、删除中、Catalog、Runtime 与 Transcript 故障 |
| F-14 | 审计 | 创建和管理动作记录 actor；actor 不形成 ownership；日志和审计不复制消息正文 |
| F-15 | Workspace | 所有管理动作均不创建、复制、迁移、清空或删除共享 Workspace |
| F-16 | 菜单契约 | Group 菜单与 active Session 菜单严格限定为本文定义项；不适用项按状态禁用或隐藏；物理删除不出现在 active 菜单 |
| F-17 | unread | unread 是 Catalog metadata；`Mark as unread` 设置未读，Session 成功打开或 Resume 后自动标记为 read，不修改 Transcript |
| F-18 | 状态同步 | SDK metadata 只同步存在性、活动时间、候选标题与 Transcript availability；平台 group/archive/unread 不被同步覆盖，`run_status` 仅来自平台运行链 |

### 6.1 菜单契约

- Group 菜单只含：`Start new session in this group`、`New group`、`Rename group`、`Delete group`；`Delete group` 仅空组可用。
- active Session 菜单只含：`Resume session`、`New group from session`、`Add to group` 子菜单、`Remove from group`、`Mark as unread`、`Archive session`。
- `New group from session` 原子化创建新组并把该 Session 移入；`Add to group` 只列同 App + role 的自定义组；已在 `Ungrouped` 时隐藏/禁用 `Remove from group`，已打开或 running 等不适用状态按规则禁用/隐藏对应项。
- Archived Session 菜单/管理入口提供 restore 与 MVP 物理删除；active Session 的菜单、截图和验收不得出现 delete。

## 7. 列表、分页与搜索规则

- 请求使用 `q`、`partition`、`limit`、`cursor`；`partition` 为系统分区或自定义 `group_id`；
- 排序固定为 `(last_activity_at, session_id)` 降序；
- 响应包含 `items`、opaque `next_cursor`、`has_more`、`ungrouped_count`、`archived_count` 等服务端权威计数；每个自定义组包含权威 `session_count`；
- cursor 至少绑定排序边界、partition、规范化 q、scope 与 schema/version；
- 授权边界每次从可信入口重新解析，不信任 cursor 中的 App/role；
- 非法、过期或条件不匹配的 cursor 返回 `invalid_session_cursor`，不得静默回第一页；
- rename 和移动分组不改变 `last_activity_at`；
- 搜索只查有效标题，不扫描 Transcript；空白搜索等同无搜索条件；
- 系统与自定义分区分别分页，折叠分区不得触发无意义的 Session 数据请求，但计数仍可显示。

## 8. 状态与动作语义

### 8.1 生命周期

```text
active --archive--> archived
archived --restore--> active (Ungrouped)
archived --delete claim--> deleting --delete transcript--> Catalog row removed
```

- `deleting` 是不可逆的删除占用状态；进入后拒绝 send、rename、move、archive 和 restore；
- Transcript 删除失败时 Catalog 保持 `deleting`，展示删除失败并允许重试删除，不恢复可发送状态；
- Catalog 记录仅在 Transcript 已确认删除或确认不存在后删除；
- 删除 Catalog 后详情与发送统一按资源不存在处理；
- archive/restore 不删除或复制 Transcript；
- 自动归档以 Catalog `last_activity_at` 为准：连续满 14 天无活动的 active、idle Session 进入 archived 并清空 `group_id`；running Session 跳过，待其回到 idle 后重新判定；
- MVP 物理删除只从 Archived Session 菜单或归档管理入口发起，且必须是 idle。

### 8.2 运行与并发

- send 开始前读取 Catalog，并以 `revision` CAS 将 `run_status=idle` 更新为 `running`；仅 `active` 可开始 send；
- Run 正常结束、失败或取消后，以 revision CAS 将 `run_status` 归还为 `idle`；
- delete 仅在 `run_status=idle` 时，以 revision CAS 将 `lifecycle_status` 改为 `deleting`；
- send 与 delete 并发时，send 先成功则 delete 返回 `session_busy`；delete 先成功则 send 返回 `session_delete_pending`；
- 多个 delete 请求只有一个 CAS 成功；并发失败者返回 `session_delete_pending` 或版本冲突；Catalog 记录物理删除后，任何重复 `DELETE` 均返回 404，不保留墓碑、不返回幂等 204；
- 不引入 mutation fence、active-run lease、外部 Runtime run state 查询或独立状态存储；Catalog `run_status` 与 `revision` 是 MVP 唯一并发协调点。

## 9. 删除确认

删除是不可恢复的物理删除，必须二次确认。确认文案明确：

- 将永久删除该 Session 的唯一 Claude Transcript 和 Catalog 记录；
- 删除后无法恢复消息或继续 resume；
- 不会删除 App + role 共享 Workspace 及其中任何文件；
- 运行中的 Session 不能删除，用户需等待结束或先停止 Run。

## 10. 非功能要求

- 安全：Catalog 和 Transcript 操作都先限定可信 tenant/App/role，不得按裸 `session_id` 访问后再判断。
- 性能：列表有服务端 page size 上限，不读取全部 Transcript 后应用层分页。
- 一致性：Catalog 不与 Transcript 双写消息；删除按“Catalog CAS 占用 → Transcript 删除 → Catalog 删除”执行。
- 可观测：日志包含 tenant_id、app_id、runtime_role、session_id、action、actor_type、actor_id、revision 和结果，不记录消息正文。
- 兼容：现有 Session ID 保持不变；详情仍从 Claude Transcript 投影；不引入旧 `conversation_id` 映射。
- 配置：Catalog 不保存 config/model；resume 使用 App + role 最新有效配置。
- 失败语义：Transcript 缺失、损坏或不兼容必须明确失败，不得由 PG、SessionStore 或其他消息副本恢复。

## 11. 非目标

- 平台 Session ID 与 Claude SDK Session ID 解耦；
- SessionStore、PostgreSQL fallback、消息双写、备份式消息副本或旧消息表承载新消息；
- mutation fence、active-run lease、独立运行锁服务；
- Session fork、分支、复制；
- 消息全文搜索；
- 文件变更归因到 Session；
- 每 Session 独立 Workspace；
- 删除共享 Workspace 或其中的文件；
- Preview/Published 或跨 App 移动 Session；
- EndUser/Account 级 ownership；
- 归档后的 TTL、自动过期或后台自动物理清理（连续 14 天无活动自动归档属于本期范围）；
- 跨节点 Transcript 迁移与灾备；
- 用户可调用的 Session reset API。

## 12. 验收场景

1. 同一 App 创建多个 Preview 与 Published Session，两侧列表、分组和计数互不泄漏。
2. 同一 Published App 的不同 EndUser/API user 可访问同一 Session；actor 只进入审计。
3. 平台响应、Catalog、SDK create/resume 和 Transcript 路径使用相同 `session_id`。
4. 超过一页且排序时间相同的记录连续翻页无重复、无遗漏。
5. title search 与系统/自定义分区组合后仍稳定分页。
6. 新建和重命名组后刷新仍保留；非空组禁止删除，空组可删除。
7. active Session 可移入自定义组或 `Ungrouped`；折叠不改变归属；各分区计数准确。
8. archive 后 Session 进入 `Archived Sessions`；restore 后进入 `Ungrouped`，历史仍由原 Transcript 读取。
9. idle Session 删除后 Catalog 和唯一 Transcript 均不存在，共享 Workspace 文件完整保留；再次 `DELETE` 返回 404，不使用墓碑或幂等 204。
10. running Session 删除返回 `session_busy`；Run 结束后可删除。
11. send/delete 并发中只允许一个 CAS 路径获胜；Catalog 已为 deleting 后的新 send 返回 `session_delete_pending`。
12. Transcript 删除失败时 Catalog 保持 deleting，可重试且不能继续 send。
13. Transcript 缺失或损坏时明确报错，不访问 SessionStore、PG 或其他消息副本。
14. Catalog 不可用时显示错误和重试，不显示“暂无会话”。
15. 代码与迁移不使用 `Conversation`、`Message` 或 `AgentRuntimeSession` 存消息或承载新 Catalog。
16. 顶部 `New session` 创建后出现在 `Ungrouped`；组内创建进入目标组；`New group from session` 创建组并移动原 Session。
17. Group 与 active Session 菜单逐项符合限定清单，非适用项被禁用/隐藏，active 菜单不出现物理删除。
18. `Mark as unread` 写入 Catalog；成功打开或 Resume 后自动标记 read；刷新后状态保持，且 Transcript 未发生消息外写。
19. active、idle Session 连续 14 天无活动后自动归档并清空 group；running 不被中途归档；restore 返回 `Ungrouped`。
20. SDK/Transcript metadata 同步只更新存在性、`last_activity_at`、候选标题与 Transcript availability，不覆盖用户标题、group/archive/unread；`run_status` 仅由平台运行链推进。

## 13. 相关决策

- [Session ID、授权、Catalog、分组、单一 Transcript、删除与并发决策](../10-决策记录/agent-session-management-decisions.md)
