> 状态: 已确认 | 日期: 2026-09-20

# Agent Session 管理交互与流程

## 关联文档

- 需求来源: [Agent Session 管理](../01-需求池/agent-session-management.md)
- PRD: [Agent Session 管理 PRD](../02-PRD/agent-session-management.md)
- 决策记录: [Agent Session 管理决策记录](../10-决策记录/agent-session-management-decisions.md)
- 现有 Workspace Shell: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 现有历史投影: [agent-session-history](../02-PRD/agent-session-history.md)

## 1. 交互目标

在 Preview/Published 共用 Session Shell 中补齐浏览、搜索、稳定分页、rename、分组、archive/restore 和物理删除，并始终限制在可信 App + `runtime_role` 边界内。用户始终能看见当前分区、计数、运行/删除状态与失败原因；错误不得降级为空列表。

## 2. 信息架构

```text
[新建 Session]
[搜索标题……]

▾ 自定义组 A                         12  [···]
    Session 标题                         [···]
▸ 自定义组 B                          3  [···]
▾ Ungrouped                           5
    Session 标题                         [···]
▸ Archived Sessions                  18

[加载更多 / 重试]
```

规则：

- 自定义组与两个系统分区都展示计数并可独立折叠；自定义组使用权威 `session_count`，列表 envelope 使用权威 `ungrouped_count`、`archived_count` 等计数；折叠偏好仅影响当前用户 UI；
- `Ungrouped` 展示无自定义组的 active Session；`Archived Sessions` 展示全部 archived Session；
- `Ungrouped` 与 `Archived Sessions` 不可重命名或删除；
- 搜索只作用于标题，并在各分区内展示匹配结果和匹配计数；
- 分区或搜索条件变化时清空旧 cursor 并加载第一页；
- Group 更多菜单只含 `Start new session in this group`、`New group`、`Rename group`、`Delete group`；仅空组启用删除；
- active Session 更多菜单只含 `Resume session`、`New group from session`、`Add to group` 子菜单、`Remove from group`、`Mark as unread`、`Archive session`，不适用项按状态禁用或隐藏；
- archived 项不能直接进入聊天，菜单/归档管理入口提供 restore 与物理 delete；active 菜单及其交互截图不得出现 delete；
- deleting 项只展示删除中/删除失败与重试，不允许发送和其他管理动作；
- Preview/Published 复用组件，但 transport 固定可信 role，组件不得传入可切换 role；
- EndUser/`user` 只作为 actor 审计身份，授权仍是可信 tenant owner chain + App + role。

## 3. 列表、搜索与分页

### 3.1 首次加载

```mermaid
sequenceDiagram
    actor U as 用户
    participant UI as Session List UI
    participant API as Session Management API
    participant C as Session Catalog

    U->>UI: 打开 Session 区
    UI->>UI: 展示分区 skeleton
    UI->>API: list partitions and authoritative counts (q="")
    API->>API: 解析 tenant + app + runtime_role
    API->>C: 查询系统/自定义分区、计数及已展开分区第一页
    C-->>API: groups + counts + page results
    API-->>UI: 分区与分页结果
    UI->>UI: 展示列表、空分区或独立错误态
```

### 3.2 加载更多

- 每个展开分区维护独立 cursor；
- 请求携带该分区上次返回的 opaque cursor；
- 加载时保留已有条目并在分区底部展示 pending；
- 成功后按 `session_id` 防御性去重并追加；
- 失败时只在对应分区底部显示“加载失败，重试”，不清空其他分区；
- `invalid_session_cursor` 提示条件已变化，并显式重载该分区第一页；
- 服务端固定按 `last_activity_at DESC, session_id DESC` 排序，UI 不重新改变跨页顺序。

### 3.3 标题搜索

- 输入 debounce，旧请求结果不得覆盖新关键词；
- 空白等同无搜索；
- 只搜索展示标题，不搜索消息正文；
- 无匹配显示“未找到匹配标题”，与分区本身为空使用不同文案；
- 搜索期间分区计数表示当前关键词匹配数；清空搜索后恢复总数；
- 搜索不读取或扫描 Claude Transcript 正文。

## 4. Rename 流程

Session 与自定义组均支持内联或对话框重命名：

```mermaid
sequenceDiagram
    actor U as 用户
    participant UI
    participant API
    participant C as Catalog

    U->>UI: 提交新名称
    UI->>UI: 本地校验并进入 saving
    UI->>API: rename(id, name, If-Match=revision)
    API->>C: 在可信 App + role 内 CAS 更新
    alt revision 匹配
        C-->>API: 更新后的资源与 revision
        API-->>UI: 成功
        UI->>UI: 替换条目
    else revision 冲突
        C-->>API: conflict
        API-->>UI: session_version_conflict 或 session_group_version_conflict
        UI->>UI: 保留输入并刷新权威数据
    end
```

- Enter 保存、Escape 取消，失焦统一取消；
- 空白、超长、控制字符在本地提示，服务端重复校验；
- 系统分区不出现重命名入口；
- rename 不改变 Session 的 `last_activity_at`；
- archived、deleting 或 running Session 不允许 rename。

## 5. 分组流程

### 5.1 新建、重命名、删除组

- Group 菜单固定为 `Start new session in this group`、`New group`、`Rename group`、`Delete group`，不得混入其他动作；
- `New group` 在当前 App + role 创建空自定义组；顶部 `New session` 创建后以 `group_id=null` 进入 `Ungrouped`，`Start new session in this group` 创建后归入当前组；
- 同边界内规范化组名重复时显示字段级错误；
- 删除前服务端重新校验组内 active Session 数量；仅计数为 0 时允许删除；
- 非空组返回 `session_group_not_empty`，UI 保留组并提示先移动或归档其中 Session；
- 删除组不删除 Session、Transcript 或 Workspace。

### 5.2 移动 Session

```mermaid
sequenceDiagram
    actor U as 用户
    participant UI
    participant API
    participant C as Catalog

    U->>UI: 选择“移动到”目标组/Ungrouped
    UI->>API: move(session_id, target_group_id|null, If-Match=revision)
    API->>C: 校验同 App + role、active + idle、目标组存在
    API->>C: CAS 更新 group_id、last_actor、revision
    C-->>API: 更新后的 Session
    API-->>UI: 成功
    UI->>UI: 从原组移除、加入目标组并更新双方计数
```

- active Session 菜单固定为 `Resume session`、`New group from session`、`Add to group` 子菜单、`Remove from group`、`Mark as unread`、`Archive session`；
- `New group from session` 创建新组并将当前 Session 移入；若任一步失败，不得留下“组已建但 Session 未移动”的半完成交互结果；
- `Add to group` 只列同 App + role 自定义组；`Remove from group` 将 `group_id` 设为 null，当前已在 `Ungrouped` 时隐藏或禁用；
- 只允许移动 active、idle、非 deleting Session；archived Session 不可 move；
- 不允许跨 App、跨 role 或移动到 `Archived Sessions`；
- 移到 `Ungrouped` 使用 `group_id=null`；
- 若并发变化导致 revision 过期，撤销本地乐观结果并刷新相关分区；
- 折叠/展开不调用移动 API，也不修改共享归属。

## 6. Archive 与 Restore

### 6.1 Archive

- archive 可用于 active、idle Session；running 时返回 `session_busy`；
- 确认文案明确“归档不会删除聊天记录或 Workspace 文件”；
- 成功后 Session 从当前自定义组或 `Ungrouped` 移入 `Archived Sessions`，自定义 `group_id` 被清空；
- archive 不停止 Run、不调用 Node、不修改 Claude Transcript；
- 当前打开的 Session 归档成功后退出聊天详情；
- 可提供短时撤销，其本质调用 restore。

### 6.2 自动归档

- 平台定时依据 Catalog `last_activity_at` 判定；active、idle Session 连续满 14 天无活动时自动 archive；
- 自动归档与手动 archive 使用同一状态转换：进入 `Archived Sessions`、清空 `group_id`，不修改 Transcript 或 Workspace；
- running Session 不在运行中自动归档，回到 idle 后重新判定；
- 自动归档不是物理删除，不启动 TTL 或后台清理。

### 6.3 Restore

- restore 将 archived、idle Session 变为 active，并放入 `Ungrouped`；
- restore 不自动打开 Session、不复制 Workspace、不移动 Transcript、不预热 Runtime；
- 用户可在恢复后再移动到自定义组；
- Transcript 缺失、损坏或不兼容时，打开详情分别显示明确错误，不显示空对话，也不从其他消息存储恢复。

## 7. Unread 与打开/Resume

- unread/read 是平台 Catalog metadata，不写入 Claude Transcript，也不依赖 SDK 原生状态；
- active Session 菜单的 `Mark as unread` 将其标记为未读；已经是 unread 时该项隐藏或禁用；
- 用户成功打开 Session 详情或 `Resume session` 成功后，平台自动将其标记为 read；加载失败不得提前清除 unread；
- unread 只表达用户待处理提示，不改变排序、`last_activity_at`、归档计时、权限或 Runtime 状态。

## 8. 物理删除流程

```mermaid
sequenceDiagram
    actor U as 用户
    participant UI
    participant API
    participant C as Session Catalog
    participant T as Claude Transcript

    U->>UI: 选择“永久删除”
    UI->>UI: 二次确认唯一消息将不可恢复，Workspace 不受影响
    U->>UI: 确认
    UI->>API: delete(session_id, If-Match=revision)
    API->>C: revision CAS: Catalog run_status=idle 且 archived → deleting
    alt Session 正在运行
        C-->>API: busy
        API-->>UI: session_busy
        UI->>UI: 保留条目，提示等待结束或先停止
    else CAS 成功
        C-->>API: deleting + new revision
        API->>T: 按同一 session_id 删除唯一 Transcript
        alt Transcript 删除成功或已不存在
            T-->>API: deleted
            API->>C: 删除 Catalog 记录
            API-->>UI: deleted
            UI->>UI: 移除条目并更新计数
        else Transcript 删除失败
            T-->>API: error
            API-->>UI: session_delete_pending
            UI->>UI: 保留 deleting 状态并提供重试
        end
    end
```

确认文案必须明确：

- 删除唯一 Claude Transcript 和 Catalog 记录后不可恢复；
- 不会删除 App + role 共享 Workspace 或任何文件；
- 运行中的 Session 不能删除；
- 删除开始后不能再发送消息。

删除失败时 Catalog 保持 `deleting`。重试只继续 Transcript/Catalog 删除，不把 Session 恢复为可发送状态。Catalog 行物理删除后重复 `DELETE` 返回 404；不写墓碑，也不返回幂等 204。

物理删除入口仅出现在 Archived Session 菜单或归档管理入口。active Session 必须先归档，因此 active 菜单和对应交互稿不展示物理删除。

## 9. Send 与 Delete 并发

```mermaid
sequenceDiagram
    participant S as Send Request
    participant D as Delete Request
    participant C as Session Catalog

    par 并发竞争
        S->>C: CAS idle+active → running
        D->>C: CAS archived+idle → deleting
    end
    alt Send CAS 先成功
        C-->>S: running
        C-->>D: session_busy
    else Delete CAS 先成功
        C-->>D: deleting
        C-->>S: session_delete_pending
    end
```

- 所有 send 在调用 SDK 前必须基于请求读取的 revision 成功完成 Catalog `run_status` CAS；
- Run 正常结束、失败或取消后以 revision CAS 回到 idle；
- Catalog 已为 `deleting` 时，任何新 send 都被拒绝；
- 多个删除请求竞争同一 revision/CAS，只有一个请求取得删除状态；失败者返回 `session_delete_pending` 或版本冲突，物理删除完成后的重复 `DELETE` 返回 404；
- send/delete 不查询、不依赖外部 Runtime run state；不使用 mutation fence、active-run lease 或独立运行状态存储。

## 10. Session 状态同步分层

```mermaid
flowchart LR
    SDK[Claude SDK metadata\n存在性/last_modified/title/tag] --> SYNC[Catalog 同步]
    T[Claude Transcript\n全项目唯一消息源] --> SYNC
    SYNC --> C[Session Catalog\nlast_activity/title/transcript availability]
    RUN[平台运行链] -->|idle/running| C
    UI[平台管理动作] -->|group/archive/unread| C
```

- SDK 不提供原生 Group，也不提供平台 archive/unread 业务状态；
- 同步可更新 Session 存在性、`last_activity_at`、未被用户 rename 覆盖的候选标题和 Transcript availability；tag 仅作为 SDK metadata，不自动映射为 Group；
- `run_status` 只由平台运行链维护，SDK `last_modified` 或其他 metadata 不得推导 running/idle；
- `group_id`、archive、unread 由 Catalog 管理，同步不得覆盖；
- 消息、工具事件与恢复上下文始终只读写 Claude Transcript，Catalog 不形成消息副本。

## 11. 直接访问特殊状态 Session

- archived：返回 `session_archived`，UI 提供 restore；
- deleting：返回 `session_delete_pending`，UI 禁止输入与发送，只展示删除状态/重试；
- 不存在或无权：按资源隐藏策略返回 not found，不泄漏其他 App/role 的存在性；
- Transcript 缺失：返回 `session_transcript_missing`，不创建空历史替代；
- Transcript 损坏或不兼容：返回对应明确错误，不尝试 PG 或其他消息 fallback。

## 12. 状态矩阵

| 状态 | 展示 | 用户动作 |
|---|---|---|
| 首屏加载 | 分区 skeleton | 等待 |
| 自定义组为空 | 组名与计数 0 | 删除组/移动 Session 进入 |
| Ungrouped 为空 | “暂无未分组 Session” | 新建 Session |
| Archived Sessions 为空 | “暂无已归档 Session” | 返回其他组 |
| 搜索无结果 | “未找到匹配标题” | 清除关键词 |
| 下一页失败 | 保留现有项，分区底部错误 | 重试 |
| Catalog 失败 | 独立错误面板 | 重试 |
| Session active + read | 常规条目 | 限定 active 菜单；可 Mark as unread |
| Session active + unread | 未读标记 | 打开/Resume 成功后自动 read；Mark as unread 隐藏/禁用 |
| Session running | 运行标记 | Resume/移动/归档等不适用项禁用或隐藏；不可物理删除 |
| Session archived | 位于 Archived Sessions | restore/delete；不展示 active 菜单 |
| Session deleting | 删除中或删除失败 | 等待/重试删除，不可 send |
| Transcript 缺失/损坏/不兼容 | 明确数据错误 | 返回/联系管理员 |
| Runtime 不可用 | 管理列表仍可用，详情报错 | 重试 |

## 13. 错误码与 UI 映射

| 错误码 | 含义 | UI 行为 |
|---|---|---|
| `invalid_session_cursor` | cursor 非法或条件不匹配 | 显式刷新对应分区第一页 |
| `invalid_session_title` | Session 标题不合法 | 保留编辑态，字段级提示 |
| `invalid_session_group_name` | 组名不合法或重复 | 保留编辑态，字段级提示 |
| `session_not_found` | 当前 App + role 不存在或被隐藏 | 移除失效项或返回列表 |
| `session_group_not_found` | 目标组不存在或被隐藏 | 刷新组列表 |
| `session_group_not_empty` | 组内仍有 active Session | 提示先移动或归档 |
| `session_archived` | 动作要求 active，但已归档 | 刷新并提供 restore |
| `session_busy` | Session 正在运行 | 保留状态，提示等待或 Stop |
| `session_delete_pending` | 已取得删除状态 | 禁止发送和其他管理动作 |
| `session_version_conflict` | Session revision 已变化 | 撤销乐观更新并刷新 |
| `session_group_version_conflict` | Group revision 已变化 | 刷新后重试 |
| `session_delete_pending` | Transcript/Catalog 删除未完成 | 保持 deleting 并提供重试 |
| `session_transcript_missing` | 唯一 Transcript 缺失 | 明确不可恢复，不显示空历史 |
| `session_transcript_corrupt` | Transcript 无法解析 | 明确数据损坏 |
| `session_incompatible` | Transcript/SDK 格式不兼容 | 提示升级或联系管理员 |
| `catalog_unavailable` | 管理数据层不可用 | 独立错误态与重试 |
| `runtime_unavailable` | 内容 Runtime/Node 不可用 | 保留管理列表，详情报错；不影响 Catalog `run_status` + revision CAS 的 send/delete 判定 |

## 14. 可访问性

- 分组使用可访问的 tree/disclosure 语义，支持键盘展开和折叠；
- rename 输入有可读 label，错误通过 `aria-describedby` 关联；
- 菜单、确认框、toast 不只依靠颜色表达状态；
- 加载、保存、移动和删除使用 `aria-busy` / status；
- 删除确认框锁定焦点，关闭后回到触发项；
- 加载更多和计数变化通过非打断式 live region 通知。

## 15. 相关决策

- [App + role 授权、同一 Session ID、分组、唯一 Transcript、物理删除与 Catalog CAS](../10-决策记录/agent-session-management-decisions.md)
