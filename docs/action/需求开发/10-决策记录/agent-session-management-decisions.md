> 状态: 已确认 | 日期: 2026-09-20

# Agent Session 管理决策记录

## 关联文档

- 需求来源: [Agent Session 管理](../01-需求池/agent-session-management.md)
- PRD: [Agent Session 管理 PRD](../02-PRD/agent-session-management.md)
- 交互与流程: [Agent Session 管理交互与流程](../06-交互与流程/agent-session-management.md)
- Session 历史投影决策: [agent-session-history-decisions](./agent-session-history-decisions.md)
- Service API 决策: [agent-service-api-decisions](./agent-service-api-decisions.md)
- Workspace 决策: [agent-workspace-files-decisions](./agent-workspace-files-decisions.md)

## 背景

当前 Agent Session 的执行与历史基于 Claude Agent SDK Runtime：Session ID 用于 SDK create/resume，消息与工具记录来自 Claude Transcript，Preview/Published 通过共享 Runtime Facade 访问。现有 Transcript 列表投影不足以支持稳定分页、用户标题、分组、归档、删除并发与审计；旧 Dify 会话模型也不能作为新能力捷径。

本文以用户最新确认覆盖旧方案：MVP 采用同一 Session ID、包含分组与物理删除、只保留 Claude Transcript 一份消息，并用简单 Catalog 状态 + revision/CAS 处理发送与删除竞态。

---

## 决策 1：Session 可见性与授权边界为 App + `runtime_role`

### 决策

Session、分组、Transcript 定位和所有管理动作必须限定在服务端可信解析出的 App + `runtime_role` 边界内；tenant owner chain 是解析 App 的上层隔离约束。Preview 与 Published 是不可跨越的物理和授权边界。

### 后果

- Catalog 唯一键、查询索引和写操作包含 tenant/App/role；
- 客户端不能自由切换 role；
- 不支持跨 App 或跨 role 移动 Session；
- 无权访问时按资源隐藏策略处理；
- 同一边界内合法主体均可管理 Session，不按创建者过滤。

---

## 决策 2：`created_by` 与 `last_actor` 仅用于审计

### 决策

Session 与 Group Catalog 记录 `created_by` 和 `last_actor`，但它们不构成 ownership，不用于列表过滤、详情授权或管理动作授权。

### 后果

- 审计字段记录 actor type 与 actor id；
- 同一 App + role 内其他合法主体可管理资源；
- 物理删除后可保留平台既有不可变审计事件，但不得记录消息正文或形成可恢复消息副本；
- 如未来需要私有 Session，必须另立需求，不能复用审计字段暗中实现。

---

## 决策 3：Service API 维持 App 级完全信任

### 决策

同一 App 的有效 API Key 属于一个信任域。请求中的 `user` / EndUser 仅用于来源、日志、统计、限流和 actor 审计，不形成 Session 强隔离。

### 理由

延续 [Agent Service API 决策 2](./agent-service-api-decisions.md#决策-2api-key-是-app-级完全信任边界)，避免 Session 管理引入与执行入口冲突的第二套授权规则。

### 后果

- Published Catalog 不按 EndUser 过滤；
- API Key 持有者在 App Published 边界内可访问已知 Session；
- 外部接口可分阶段开放，但底层授权不能按 `user` 私有化。

---

## 决策 4：MVP 平台 Session ID 与 Claude SDK Session ID 使用同一 ID

### 决策

平台 API、Catalog、Claude SDK create/resume 和 Transcript 定位直接使用同一个 `session_id`。MVP 不建立 platform session ID、SDK session ID 的映射、别名或双 ID 生命周期。

### 理由

- 当前产品没有已确认的双 ID 需求；
- 提前解耦会增加映射一致性、删除、恢复和排障成本；
- 直接复用同一 ID 可让 Catalog 与唯一 Transcript 的关系清晰且可验证。

### 后果

- API 和 Catalog 不增加 `sdk_session_id` 一类字段；
- 删除、历史读取和 resume 都按同一 ID 定位；
- 未来只有跨运行时迁移、外部 ID 约束或 SDK 生命周期冲突被证明确有必要时，才通过新 ADR 演进；
- 本期不预埋兼容层。

---

## 决策 5：新增独立轻量 Session/Group Catalog

### 决策

新增轻量 Catalog 承载 Session 与自定义组的管理元数据。Session Catalog 保存边界键、同一 `session_id`、标题、`lifecycle_status`、`run_status`、可选 `group_id`、时间、revision 和 actor；Group Catalog 保存组名、排序、revision 和 actor。

Catalog 是管理投影与并发协调点，不是执行引擎，也不是消息存储。

### 后果

- Session 生命周期至少包含 `active`、`archived`、`deleting`，运行状态包含 `idle`、`running`；
- 创建、管理和发送状态转换通过 Catalog revision/CAS；
- Catalog 不保存配置、模型、消息正文或工具结果；
- 列表可在 Runtime 不可用时工作，但详情和 resume 仍依赖唯一 Transcript；
- 不复用 `Conversation`、`Message`、`AgentRuntimeSession` 承载 Catalog 或消息。

---

## 决策 6：全项目唯一消息存储是 Claude Transcript

### 决策

用户消息、助手消息、工具调用与结果、上下文和 SDK resume 所需记录只保存在 Claude Transcript。禁止 SessionStore、PostgreSQL fallback、旧 `Conversation` / `Message` 双写、恢复副本、缓存式永久副本或任何其他消息持久层。

### 理由

- 一份消息消除多份记录之间的一致性、顺序和恢复分歧；
- Claude SDK 已以 Transcript 提供历史和 resume；
- Catalog 只需管理索引，不应演变为第二消息源。

### 后果

- 历史详情只从 Claude Transcript 投影；
- Catalog、审计、日志与搜索索引不得保存可还原完整消息链的内容；
- Transcript 丢失、损坏或不兼容时必须明确报错，不能从 SessionStore、PG 或其他位置兜底；
- MVP 不支持消息全文搜索；
- 物理删除 Transcript 后消息不可恢复。

---

## 决策 7：Preview/Published 隔离，同 role 共享 Workspace

### 决策

Preview 与 Published 的 Runtime、Transcript 与 Catalog 物理隔离；同一 App + role 下所有 Session 共享该 role 的 Workspace，不创建 Session 独立目录或 mount。

### 后果

- rename、move、archive、restore 和 delete 不修改 Workspace；
- 物理删除 Session 只删除对应 Catalog 与唯一 Transcript，绝不删除或清空共享 Workspace；
- 不记录“文件由哪个 Session 创建”的归因；
- Session 独立 Workspace 如未来需要，必须另立需求。

---

## 决策 8：Group 无 SDK 原生能力，由平台 PostgreSQL 实现

### 决策

Claude Agent SDK 不提供原生 Group。MVP 由平台 PostgreSQL Group/Session Catalog 在 App + `runtime_role` 边界内实现自定义组的新建、重命名、删除空组、移动 Session、折叠和计数，并提供 `Ungrouped` 与 `Archived Sessions` 两个系统分区。SDK tag 不映射为 Group。

### 规则

- Group 菜单只含 `Start new session in this group`、`New group`、`Rename group`、`Delete group`，仅空组可删；
- 顶部 `New session` 创建的 Session 默认 `group_id=null`，进入 `Ungrouped`；组内创建直接设置目标 `group_id`；
- active Session 菜单只含 `Resume session`、`New group from session`、`Add to group`、`Remove from group`、`Mark as unread`、`Archive session`，不适用项按状态禁用或隐藏；
- `New group from session` 创建组并移动该 Session；
- 只有 active、idle Session 可在自定义组与 `Ungrouped` 间移动；
- 非空组不可删除，系统分区不可重命名或删除；
- active 且 `group_id=null` 属于 `Ungrouped`；
- archived Session 统一属于 `Archived Sessions`；archive 清空 `group_id`，restore 回到 `Ungrouped`；
- 折叠是用户 UI 偏好，不改变共享 Catalog；
- 计数由服务端按可信 App + role 和当前查询条件计算。

### 后果

- 分组不是文件夹，不改变 Transcript、Runtime 或 Workspace 路径；
- 不支持跨 App/role 移动；
- 删除组不会级联删除或移动 Session；
- 列表接口需返回组信息、系统分区和计数；
- 物理删除入口只位于 Archived Session 菜单或归档管理入口，不混入 active Session 菜单及截图。

---

## 决策 9：列表使用 keyset cursor，搜索只查标题

### 决策

Session 分区列表使用 `(last_activity_at, session_id)` 的 keyset/cursor 分页，两列固定降序。cursor 绑定 scope、partition、规范化 q 与版本；不使用 offset。搜索仅查询有效标题，不扫描消息正文。

### 后果

- 响应包含 `items`、`next_cursor`、`has_more`、`ungrouped_count`、`archived_count` 等权威计数；每个自定义组包含权威 `session_count`；
- cursor 不匹配返回 `invalid_session_cursor`，不得静默重置；
- rename 与移动分组不改变 `last_activity_at`；
- page size 有默认值和硬上限；
- 游标提供确定性边界，不承诺并发写入期间的全局快照。

---

## 决策 10：Archive/restore 是组织状态，14 天自动归档，MVP 同时支持物理删除

### 决策

archive/restore 在 Catalog 中转换 `active`/`archived`，不修改 Transcript。用户可手动立即 archive；active、idle Session 连续 14 天无活动时平台自动 archive，running Session 跳过并在回到 idle 后重新判定。两种 archive 都清空 `group_id`，restore 回到 `Ungrouped`。

物理删除保留为 MVP 能力，但只从 Archived Session 菜单或归档管理入口发起；它删除 Catalog 记录与该 Session 唯一的 Claude Transcript，且不可恢复。运行中禁止删除。

### 删除顺序

1. 在可信 App + role 内读取 Session；
2. 以 revision/CAS 校验 `run_status=idle`，并将生命周期改为 `deleting`；
3. 删除同一 `session_id` 对应的唯一 Claude Transcript；
4. Transcript 已删除或确认不存在后，删除 Catalog 记录；
5. 任一步失败都返回明确错误；Transcript 删除失败时 Catalog 保持 `deleting`，后续仅允许重试删除。

### 后果

- 删除不会触碰共享 Workspace；
- `deleting` 后拒绝 send、rename、move、archive 和 restore；
- 删除完成后历史、resume 和管理均按不存在处理；
- archive 后进入 `Archived Sessions`，restore 后进入 `Ungrouped`；
- 自动归档依据 Catalog `last_activity_at`，不等于 TTL；归档后的自动物理清理仍是非目标；
- active Session 菜单不出现 delete。

---

## 决策 11：发送/删除并发只使用 Catalog 状态 + revision/CAS

### 决策

不引入 mutation fence、active-run lease 或独立运行锁。send 与 delete 在同一 Session Catalog 记录上竞争 CAS：

- send：`active + idle` → `active + running`；
- Run 完成/失败/取消：`running` → `idle`；
- delete：`archived + idle` → `deleting + idle`。

### 并发结果

- send 先成功，delete 返回 `session_busy`；
- delete 先成功，后续 send 返回 `session_delete_pending`；
- 多个 delete 请求只有一个取得删除状态，其余返回 `session_delete_pending` 或版本冲突；Catalog 行物理删除后重复 `DELETE` 返回 404，不使用墓碑或幂等 204；
- 所有状态写入推进 revision，过期 `If-Match` 返回 `session_version_conflict`。

### 理由

MVP 只需在 Catalog 管理入口与发送入口间建立清晰互斥。额外 fence/lease 会引入续租、过期、状态存储不可用和恢复协议，而当前范围没有证明这些复杂度必要。

### 后果

- `run_status=idle|running` 必须进入 Catalog 与所有 Session DTO；所有 send 必须在调用 SDK 前基于请求读取的 revision 完成 Catalog CAS；
- 所有 Run 终态路径必须尝试把 `run_status` 归还 idle；
- send/delete 不查询或依赖外部 Runtime run state；running 状态异常残留的运维修复属于 Catalog 状态修复，不以另建 lease 解决；
- 管理 API 使用 revision/ETag，不混用 SDK binding generation。

---

## 决策 12：错误态显式，不得降级为空列表

### 决策

空列表、搜索无结果、Catalog/Runtime/Transcript 失败、运行中、删除中和版本冲突是不同产品状态。API 返回稳定错误，UI 保留现有内容并提供相应重试或恢复动作。

### 错误集合

至少包括：`invalid_session_cursor`、`invalid_session_title`、`invalid_session_group_name`、`session_not_found`、`session_group_not_found`、`session_group_not_empty`、`session_archived`、`session_busy`、`session_delete_pending`、`session_version_conflict`、`session_group_version_conflict`、`session_transcript_missing`、`session_transcript_corrupt`、`session_incompatible`、`catalog_unavailable`、`runtime_unavailable`。认证失败沿用 surface 平台级 401/403。组与删除状态错误只使用上述长名，旧短名不得兼容保留。

明确删除旧方案中的运行状态不可用与 SessionStore 不可用错误码：MVP 不依赖外部 Runtime run state、active-run lease/state store，也不存在 SessionStore 消息恢复路径。

---

## 决策 13：Catalog revision 是唯一管理并发版本

### 决策

rename、分组、archive、restore、move、read/unread、send 状态和 delete 统一使用 Catalog `revision` 与 CAS；管理 API 通过 `If-Match` 表达预期版本。MVP 直接使用同一个 Session ID 作为平台 ID 与 Claude SDK ID，不建立 binding 表、generation 或映射层。

### 后果

- 列表/详情返回 revision，单资源响应可返回 ETag；
- 并发冲突不得静默覆盖；
- SDK 内部 reset 若未来证明会改变 Session ID 并要求保留平台 ID稳定性，再单独立项设计映射，不在本期预埋；
- MVP 不提供用户 reset API。

---

## 决策 14：配置与模型不进入 Catalog，resume 使用最新有效配置

### 决策

Catalog 不保存配置或模型快照，列表不暴露 config/model。Session resume 使用当前 App + role 最新有效配置。详情保留既有 runtime config/model 字段以兼容客户端；现有 `set_model` 运行态能力不在本需求中改变。

### 后果

- rename、move、archive、restore 和 delete 不读写配置与模型；
- 配置发布后旧 Session 无需迁移 Catalog；
- 运行态模型选择不被解释为 Catalog 字段。

---

## 决策 15：Preview 与 Published 提供同构管理语义

### 决策

Preview Console、Published Web、Published Service API 使用同构 schema、状态和错误语义，覆盖分页列表、搜索、rename、分组、archive/restore 与 delete；认证入口不同，但服务端都固定可信 App + role。

### 后果

- Preview 固定 preview role；Published Web 与 Service API 固定 published role；
- EndUser/`user` 只作为 actor，不形成 ownership；
- 三类入口共享领域用例和契约测试；
- 兼容端点是否保留由接口设计确定，但不能产生第二套消息存储或授权语义。

---

## 决策 16：SDK metadata、平台状态与 Transcript 分层同步

### 决策

Session 状态按职责分层：

- Claude Agent SDK 只提供 Session 存在性、`last_modified`、标题、tag 等 metadata，不提供 Group、archive、unread 业务状态；
- Catalog 同步 `last_activity_at`、未被用户 rename 覆盖的候选标题和 Transcript availability；
- `run_status` 仅由平台运行链写入和推进，不从 SDK metadata 推导；
- `group_id`、archive、unread/read 由平台 PostgreSQL Catalog 管理，metadata 同步不得覆盖；
- Claude Transcript 是全项目唯一消息源，Catalog 只保存管理 metadata。

### 后果

- SDK tag 不作为 Group 或分组归属；
- Transcript 缺失可更新 availability 并显式报错，但不能从 Catalog 恢复消息；
- 用户 rename、group、archive、unread 不因同步而回退；
- unread 由用户 `Mark as unread` 设置，Session 成功打开或 Resume 后自动标为 read；打开失败不清除 unread。

---

## 决策 17：MVP 范围与非目标

### MVP 包含

- Session 列表、keyset 分页与标题搜索；
- rename；
- 自定义组 CRUD（仅删除空组）、移动、折叠与计数；
- `Ungrouped`、`Archived Sessions`；
- 手动 archive/restore 与连续 14 天无活动自动归档；
- Catalog unread/read，成功打开或 Resume 后自动 read；
- 仅从 Archived Session 菜单/归档管理入口发起 idle Session 物理删除；
- 同一平台/SDK Session ID；
- 唯一 Claude Transcript；
- Catalog 状态 + revision/CAS 并发控制；
- App + role 授权和 actor 审计。

### 明确不包含

- 平台/SDK Session ID 解耦；
- SessionStore、PG fallback 或任何消息副本；
- mutation fence、active-run lease 或独立运行锁；
- fork/分支、消息全文搜索、文件归因；
- Session 独立 Workspace 或删除共享 Workspace；
- 跨 App/role 移动、EndUser ownership；
- SDK 原生 Group 或 SDK 持久化 group/archive/unread；
- 归档后 TTL、自动物理清理、跨节点 Transcript 灾备。

## 检查清单

- [x] PRD 已链接本决策记录。
- [x] 交互与流程已链接本决策记录。
- [x] 需求池入口已链接本决策记录。
- [x] 状态仍为“已确认”，日期未变。
- [x] 已覆盖同一 Session ID、分组、物理删除、唯一 Transcript 和简单 Catalog CAS。
- [x] 已删除物理删除非目标、SessionStore/PG fallback、mutation fence 与 active-run lease 等冲突表述。
