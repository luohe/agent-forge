# Agent Workspace 文件与目录管理 — 后端 TRD

> 状态: 已完成（CRUD 与 raw 字节通道已落地，后端 raw 链路定向测试 145 passed；真实链路验收见任务拆解阶段 5） | 日期: 2026-09-13

## 关联文档

- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 前端 TRD: [agent-workspace-files-frontend](./agent-workspace-files-frontend.md)
- 决策记录: [agent-workspace-files-decisions](../10-决策记录/agent-workspace-files-decisions.md)

## 1. 概述

重建 Web → Console → Node Agent → 宿主机 Workspace 的完整管理链路，同时服务 Preview 与 Published。普通文件操作由 Node Agent 执行，不进入 Runner 容器；同一 surface 的 Runner 通过 bind mount 与 Node Agent 共享同一目录，Preview 与 Published 使用永久隔离的物理根目录且不共享 mount。发布/重发只更新配置，文件绝不跨 surface 复制、覆盖、合并或回流。

最新 HITL 接线不改变 Workspace 存储职责。Workspace 是 App/Role 资源，不是 Session 命令：新建独立 Facade、Port 和 Gateway，不扩展 `AgentSessionRuntimeFacade`、`SessionGateway`、InteractionBroker 或 Session SSE。

## 2. 分层与依赖方向

```text
Preview Console Controller / Published Web Controller
  → WorkspaceFacade
    → WorkspaceInstanceResolver Port
    → WorkspaceGateway Port
      → NodeWorkspaceGateway
        → NodeAgentClient / NodeHttpTransport
          → Node Agent HTTP Surface
            → SecurePosixWorkspaceStore
              → host apps/{role}/{app_id}/workspace
                    ↕ bind mount
                Runner /app-data/workspace
```

新增建议：

```text
api/core/agent_sdk/application/workspace/
├── contracts.py
├── errors.py
├── ports.py
└── facade.py

api/core/agent_sdk/adapters/node_workspace_gateway.py
api/core/agent_sdk/node/secure_posix_workspace_store.py
api/services/agent_workspace_composition.py
api/controllers/console/agent/preview_workspace.py
api/controllers/web/agent_workspace.py
```

业务契约由 application 层拥有；HTTP、OpenDAL、POSIX 和 Docker 都是外层细节。

## 3. Workspace 领域模型

### 3.1 标识与路径

- `WorkspaceKey`：由可信 owner chain 和实例解析构造，至少包含 tenant/app/runtime role/instance/generation/node 信息；产品层的 `preview | published` surface 映射到可信 `RuntimeRole`。终端用户 identity 属于授权与审计上下文，不改变同一 Published App 的共享 Workspace identity。
- `WorkspacePath`：规范化 POSIX 相对路径；禁止绝对路径、NUL、反斜杠、`.`、`..` 和空 segment。
- Preview/Published root 必须由服务端按 surface 分别解析为不同物理目录；发布流程无文件同步分支。
- Published identity 来自已认证终端用户，且必须先验证其可访问目标 App；所有此类用户拥有完整 CRUD。
- 浏览器不能传 app_id、tenant prefix、Node URL 或宿主机绝对路径。
- Console API 固定 workspace scope；`.claude/` 不开放。

### 3.2 Port

```python
class WorkspaceStore(Protocol):
    def list_dir(self, path: WorkspacePath, *, cursor: str | None, limit: int) -> WorkspacePage: ...
    def stat(self, path: WorkspacePath) -> WorkspaceEntry: ...
    def read_file(self, path: WorkspacePath, *, max_bytes: int) -> WorkspaceFile: ...
    def write_file(self, command: WriteFileCommand) -> WorkspaceEntry: ...
    def create_directory(self, command: CreateDirectoryCommand) -> WorkspaceEntry: ...
    def delete_file(self, path: WorkspacePath) -> None: ...
    def delete_directory(self, command: DeleteDirectoryCommand) -> None: ...
    def rename(self, command: RenameCommand) -> WorkspaceEntry: ...
    def move(self, command: MoveCommand) -> WorkspaceEntry: ...
```

Facade 负责业务策略；Store 负责路径内的存储机制。不要用布尔参数隐藏不同命令，递归目录删除和普通文件删除使用独立命令。

## 4. SecurePosixWorkspaceStore

现有 `local_file_store.py` 只支持基础 CRUD，后续由单一 `SecurePosixWorkspaceStore` 替代；迁移期可保留 deprecated wrapper，但最终不得存在两套本地 CRUD。

### 4.1 安全要求

- 以预打开 Workspace 根目录 fd 为操作锚点，优先使用 `dir_fd`/openat 风格 API。
- 中间目录逐级校验并禁止跟随 symlink；不得只做一次 `realpath` 后再按字符串路径操作。
- symlink 仅作为链接本身处理；递归删除绝不跟随 target。
- source 与 destination 双向校验。
- Workspace 根不可删除、移动、重命名。
- 目录不可移动到自身或自己的后代。
- `app_id`、role 和实例目录由可信记录解析；Node 路由参数不能直接拼出任意根路径。

### 4.2 操作语义

- list：仅列当前目录直接子项，稳定排序，返回类型、size、mtime、revision；强制服务端分页上限，使用 opaque cursor，并明确返回 `next_cursor`/`truncated`。
- metadata read：只允许普通文件；最多按 `AGENT_WORKSPACE_FILE_MAX_BYTES` 探测 UTF-8 内容以确定 `binary`、`editable` 和 `truncated`，正文不进入 JSON。
- raw read：返回原始 bytes，使用与写入/上传相同的 `AGENT_WORKSPACE_FILE_MAX_BYTES` 上限；携带合法 quoted ETag、`private, no-cache` 与 `nosniff`，支持 `If-None-Match`/304；HTML、SVG、JS、CSS 强制 attachment。
- write：同目录临时文件，写入并 flush，按策略 fsync，然后 `os.replace`；失败时旧文件保持完整。
- mkdir：默认仅创建一层；`parents` 如开放必须显式。
- delete file：删除文件或 symlink 本身，不接受目录。
- delete directory：空目录正常删除；非空目录只有 `recursive=true` 才执行。
- rename：只接收 basename，默认不覆盖。
- move：仅限同一 Workspace；使用本地 rename；`EXDEV` 返回 unsupported，不隐式复制后删除。

### 4.3 状态与配额

- list/read/delete 在 maintenance 可用；write/mkdir/rename/move 禁止。
- `AGENT_WORKSPACE_FILE_MAX_BYTES` 单位 bytes，默认 15 MiB（15728640）；metadata read 超限返回 truncated/不可编辑状态，raw/write/upload 超限返回 413 `workspace_file_too_large`。API 与 Node 使用同名部署配置，Node 作为权威二次校验；该值不注入 per-Agent `runtime_env`。
- 总容量、文件数与递归操作节点上限通过策略 Port 注入；实现需与独立 quota hardening 需求对齐。
- 不做长期 metadata cache，Node Agent 每次读取同一宿主机目录，以看到容器直接变更。

## 5. Node Agent HTTP Surface

在现有文件入口基础上补完整 CRUD，并保留当前 `_file_store` 的实例 fencing：

- 每个请求必须携带 `instance_id + generation`。
- Node 根据 ContainerManager 中可信实例取得 `data_path`，不相信调用方提供根路径。
- scope 固定为 workspace。
- 请求体有上限；路径由 JSON/query 正确编码，不手拼 URL。
- 领域错误统一映射稳定 HTTP code/error code。

建议内部路由：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/nodes/apps/{app_id}/workspace/entries?path=&cursor=&limit=` | list |
| GET | `/nodes/apps/{app_id}/workspace/file?path=` | read |
| PUT | `/nodes/apps/{app_id}/workspace/file` | create/write |
| POST | `/nodes/apps/{app_id}/workspace/directory` | mkdir |
| DELETE | `/nodes/apps/{app_id}/workspace/file?path=` | delete file |
| DELETE | `/nodes/apps/{app_id}/workspace/directory?path=&recursive=` | delete directory |
| POST | `/nodes/apps/{app_id}/workspace/rename` | rename |
| POST | `/nodes/apps/{app_id}/workspace/move` | move |

内部请求统一携带 `instance_id`、`generation`；可以放 query/header/body，但必须由 Node Client 自动附加，不能由浏览器控制。

## 6. Node Client、Gateway 与 Console

### 6.1 Transport

`NodeAgentClient` 当前 transport 缺 PUT/DELETE。扩展为通用 request 或补对应方法；生产 `NodeHttpTransport` 必须继续执行 container-gone 信号识别和稳定错误翻译。

### 6.2 Workspace Gateway

新增 `NodeWorkspaceGateway`，负责：

- 从 resolved instance 取 node URL/app/instance/generation；
- 调用 Node Client；
- 将 HTTP payload 转为 application contracts；
- 将 Node 错误转换为 Workspace 领域错误。

不得把文件方法加入已经承担 Session 与 HITL 的 `SessionGateway`。

### 6.3 Facade 与 Controller

- `WorkspaceFacade` 负责 owner chain、surface/identity 授权、实例状态、maintenance 动作策略、审计和 Gateway 调用。
- Controller 只做认证、请求解析、Facade 调用和响应映射；Preview 校验编辑权限，Published 校验终端用户已认证且可访问 App，随后开放完整 CRUD。
- Preview 使用 Console 路由适配器，Published 使用 Web API 路由适配器；两者共用同一 Facade/领域契约，分别执行编辑者认证与 Web App 终端用户认证，避免继续扩肥 Session Controller。
- 现有 `preview_session_files.py` 上传旁路后续迁入同一 Facade，避免重复 owner/instance/node 解析。

## 7. 容器并发与生命周期

普通 CRUD 不暂停容器。同一 surface 的 Node Agent 和 Runner 遵循共享 POSIX 目录的并发语义；文件保存使用原子替换降低读到半截内容的风险。Preview 与 Published 的 root、mount、实例解析和审计维度始终分离；发布/重发不得触发任何文件复制、覆盖、合并或回流。

以下操作才需要 maintenance 和容器协调：

- Workspace 整体恢复或清空；
- Snapshot 切换；
- 节点迁移；
- 本地物化 generation 替换。

这类操作必须阻止新 Run、停/冻结容器、切换目录、更新 generation 后再恢复。

## 8. OpenDAL/S3 后续演进

不把 Dify 的 `BaseStorage` 当作 Workspace Port。后续新增：

- `OpenDALWorkspaceSnapshotStore`：immutable blob + manifest；
- `WorkspaceMaterializer`：S3 snapshot hydrate 到 Node 本地 generation；
- checkpoint：稳定点将本地变化写回新 snapshot；
- lease/generation CAS：阻止旧节点迟到提交。

Runner 不持有 S3 凭证，不直接使用 S3/FUSE。S3 的目录是逻辑 prefix，rename/move 通常为 copy+delete，公共契约不得承诺 POSIX 原子性。Snapshot namespace 必须包含 runtime role，hydrate/checkpoint 只能作用于同一 Workspace identity；不得形成 Preview → Published 发布通道或 Published → Preview 回流通道。

## 9. 错误码

| 场景 | HTTP | code |
|---|---:|---|
| 非法/越界路径 | 400 | `workspace_invalid_path` |
| root 敏感操作 | 400 | `workspace_root_operation_forbidden` |
| 不存在 | 404 | `workspace_entry_not_found` |
| owner chain 不匹配 | 404 | 沿用资源隐藏语义 |
| 目标已存在 | 409 | `workspace_entry_exists` |
| 类型冲突 | 409 | `workspace_entry_type_conflict` |
| 非空目录未声明递归 | 409 | `workspace_directory_not_empty` |
| revision 冲突 | 409 | `workspace_revision_conflict` |
| 实例 generation 过期 | 409 | 沿用 stale instance/generation 语义 |
| maintenance 禁止写操作 | 423 | `workspace_readonly` |
| 文件过大 | 413 | `workspace_file_too_large` |
| 配额超限 | 413 | `workspace_quota_exceeded` |
| 后端不支持 | 422 | `workspace_operation_unsupported` |

## 10. 测试

- Store：完整文件/目录 CRUD、原子写、冲突、root、symlink、TOCTOU 防护、递归删除。
- Surface：路由、大小限制、错误映射、instance/generation fencing。
- Client/Transport：query 编码、PUT/DELETE、container-gone。
- Facade/Controller：owner chain、Preview 编辑权限、Published 已认证 App 访问权限及完整 CRUD、surface/identity 审计字段、跨租户隐藏。
- 隔离：Preview/Published 解析到不同物理根和 mount；发布/重发不产生文件 I/O；任何跨 surface 路径均拒绝。
- 运行态：同一 surface 中容器运行时双向可见；容器停止时仍可 CRUD；不同 surface 修改互不可见。
- 不默认本地运行 integration tests；真实链路在重建镜像后验收。
