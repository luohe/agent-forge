# Agent Workspace 文件管理决策记录

> 状态: 已确认 | 日期: 2026-09-12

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

**理由**：Workspace 由 Node Agent 持有，API 与目标目录可能不在同一主机；普通 CRUD 不应依赖容器存活。Node Agent 与容器通过同一 bind mount 共享修改。

## 决策 2：Workspace 不属于 Session/HITL

**决定**：新增独立 Workspace Facade、Port、Gateway 和 Controller；不扩展 SessionGateway，不走 takeover、InteractionBroker 或 HITL SSE。

**理由**：Workspace 是 App/Role 资源，没有 session_id；HITL 的 ownership、反向审批和 SSE 生命周期不适用于文件 CRUD。可以复用可信实例解析、container-gone 翻译和 `instance_id + generation` fencing 模式。

## 决策 3：本地 active Workspace 使用安全 POSIX Adapter

**决定**：以一个 `SecurePosixWorkspaceStore` 替代并最终移除现有 `LocalFileStore`，不保留两套本地 CRUD。业务规则位于 Workspace Facade/领域模型，Adapter 只承载 POSIX 机制。

**理由**：Agent 可通过 Bash 并发修改 bind-mounted 目录并制造 symlink。OpenDAL 0.46 `fs` 的 root 不是 capability-rooted 安全沙箱；词法路径校验或先 realpath 后操作无法消除 TOCTOU。递归删除和移动扩大了风险，需要 fd-relative、no-follow 的本地安全实现。

**重评条件**：OpenDAL capability-rooted SecureFs 正式发布并验证，或运行时改变为不能并发制造 symlink 的受控模型。

## 决策 4：OpenDAL 用于后续 S3 快照与物化

**决定**：后续通过独立 `OpenDALWorkspaceSnapshotStore` 保存 immutable blob/manifest；Runner 始终使用本地物化目录。节点启动或迁移时 hydrate，稳定点或显式操作 checkpoint。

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

**后果**：编辑者和 Agent 可并发操作同一目录。写入采用原子替换；接口返回 opaque revision，为后续 If-Match 冲突检测留口。
