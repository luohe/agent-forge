# Agent Workspace 文件管理决策记录

> 状态: 进行中 | 日期: 2026-09-12

## 关联文档

- 需求来源: [agent-workspace-files](../01-需求池/agent-workspace-files.md)
- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 后端 TRD: [agent-workspace-files-backend](../03-TRD/agent-workspace-files-backend.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 交互流程: [agent-workspace-files](../06-交互与流程/agent-workspace-files.md)
- 任务拆解: [agent-workspace-files](../07-任务拆解与排期/agent-workspace-files.md)
- 测试验收: [agent-workspace-files](../08-测试验收/agent-workspace-files.md)
- Runtime 架构: [app-runtime-architecture](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)

## 决策 1：文件管理由 Node Agent 执行

**决定**：Console 通过绑定节点的 Node Agent 管理宿主机 Workspace；不进入 Runner 容器、不使用 `docker exec`，API 服务不直接访问节点目录。

**理由**：Workspace 由 Node Agent 持有，API 与目标目录可能不在同一主机；普通 CRUD 不应依赖容器存活。同一 runtime role 的 Node Agent 与 Runner 通过同一 bind mount 共享修改，Preview 与 Published 的 mount source 保持隔离。

## 决策 2：Workspace 不属于 Session/HITL

**决定**：新增独立 Workspace Facade、Port、Gateway 和 Controller；不扩展 SessionGateway，不走 takeover、InteractionBroker 或 HITL SSE。

**理由**：Workspace 是 App/Role 资源，没有 session_id；HITL 的 ownership、反向审批和 SSE 生命周期不适用于文件 CRUD。可以复用可信实例解析、container-gone 翻译和 `instance_id + generation` fencing 模式。

## 决策 3：本地 active Workspace 使用安全 POSIX Adapter

**决定**：以一个 `SecurePosixWorkspaceStore` 替代并最终移除现有 `LocalFileStore`，不保留两套本地 CRUD。业务规则位于 Workspace Facade/领域模型，Adapter 只承载 POSIX 机制。

**理由**：Agent 可通过 Bash 并发修改 bind-mounted 目录并制造 symlink。OpenDAL 0.46 `fs` 的 root 不是 capability-rooted 安全沙箱；词法路径校验或先 realpath 后操作无法消除 TOCTOU。递归删除和移动扩大了风险，需要 fd-relative、no-follow 的本地安全实现。

**重评条件**：OpenDAL capability-rooted SecureFs 正式发布并验证，或运行时改变为不能并发制造 symlink 的受控模型。

## 决策 4：OpenDAL 用于后续 S3 快照与物化

**决定**：后续通过独立 `OpenDALWorkspaceSnapshotStore` 保存 immutable blob/manifest；Runner 始终使用本地物化目录。节点启动或迁移时 hydrate，稳定点或显式操作 checkpoint。Snapshot namespace 必须包含 runtime role，hydrate/checkpoint 只能作用于同一 Workspace identity。

**理由**：S3 是对象存储，不具备 POSIX 目录、原子 rename、锁、inotify 和随机小写入语义。只切换 OpenDAL scheme 不能满足 Claude Agent SDK、Bash、Git 和语言工具的工作目录要求。

## 决策 5：不扩展 Dify BaseStorage 作为 Workspace 契约

**决定**：Workspace 自己定义 `WorkspaceStore` Port；OpenDAL Snapshot Adapter 可以直接使用 Operator，但业务核心不依赖 `extensions.ext_storage`。

**理由**：现有 BaseStorage 只有对象级 save/load/exists/delete/scan，缺少目录、非递归列表、revision、条件写、移动和快照提交语义。强行扩展会让通用业务存储承担 Workspace 专属规则。

## 决策 6：递归与覆盖必须显式

- 文件删除和目录删除分开。
- 非空目录删除必须 `recursive=true`。
- 根目录不可删除、移动或重命名。
- rename/move 默认不覆盖。
- symlink 只删除链接本身，不跟随目标。
- S3 后端未来不承诺 move 或目录操作具备 POSIX 原子性。

## 决策 7：普通 CRUD 不协调容器生命周期

**决定**：list/read/write/mkdir/delete/rename/move 直接在 Node Agent 执行，不主动暂停容器。整体恢复、快照切换、迁移和清空必须进入 maintenance，阻止新 Run，并更新 generation。

**后果**：编辑者或 Published 终端用户可与同 surface 的 Agent 并发操作同一目录。写入采用原子替换；接口返回 opaque revision，为后续 If-Match 冲突检测留口。

## 决策 8：Preview 与 Published 共用 Shell，但 Workspace 永久隔离

**决定**：Preview 与 Published 复用同一套 VS Code 风格常驻双栏 Shell、`AgentFileTree`、Monaco 和文件领域能力，但分别使用 `RuntimeRole.PREVIEW` 与 `RuntimeRole.PUBLISHED` 的实例、物理根、bind mount、generation 和客户端缓存 namespace。同一 surface 内 Node 与 Runner 共享目录，不同 surface 永不共享可写 Workspace。

**理由**：共享 UI 能保证一致体验，而沿用现有 role-scoped runtime 可以避免跨节点共享存储、共享目录删除、双层 fencing 和历史数据迁移的复杂度。隔离边界必须覆盖后端实例解析与前端 query key，不能只依靠视觉入口区分。

## 决策 9：发布与重发仅更新配置

**决定**：首次发布、重发、配置更新和版本切换只更新 Published 配置，不复制、覆盖、合并、初始化或回流 Preview/Published 文件。后续 snapshot、hydrate 和 checkpoint 只能用于同一 Workspace 自身的备份、恢复或节点迁移，不得成为跨 surface 发布通道。

**理由**：Published Workspace 允许终端用户在线修改，隐式同步会覆盖生产数据并引入无法自动解决的双向冲突。若未来需要显式同步，必须作为独立需求定义预览、冲突和恢复策略。

## 决策 10：Published 已认证终端用户拥有完整 CRUD

**决定**：所有已认证且可访问目标 Published App 的终端用户均可对该 App 的生产 Workspace 执行 list/read/write/mkdir/delete/rename/move。不同终端用户共享该 Published App 的同一生产 Workspace；匿名或无 App 访问权请求在到达 Node 前拒绝。

**理由**：Published Workspace 是 App + runtime role 资源，不是终端用户私有存储。Published Web Controller 必须使用独立于 Console 编辑者的认证适配器，并将 actor、surface、路径和结果写入不含文件内容的审计日志。

## 决策 11：搜索本期仅保留禁用入口

**决定**：常驻 Shell 保留可见的搜索模块入口和可访问 tooltip，但入口不可进入搜索流程；不注册搜索快捷键，不增加 search API 或索引，也不得通过递归 list 模拟搜索。

**理由**：保留稳定的信息架构和后续扩展位置，同时避免在没有性能、安全和分页设计时引入无界目录扫描。Preview 与 Published 使用相同的禁用状态。
