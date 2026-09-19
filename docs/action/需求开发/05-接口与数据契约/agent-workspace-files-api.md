# Agent Workspace 文件与目录管理 — 接口契约

> 状态: 已完成（Preview Console + Published Web 端点落地，OpenAPI 与前端 contract 已生成） | 日期: 2026-09-13 | 范围: Agent v2 Preview / Published Workspace

## 关联文档

- 需求来源: [agent-workspace-files](../01-需求池/agent-workspace-files.md)
- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- TRD: [后端](../03-TRD/agent-workspace-files-backend.md) / [前端](../03-TRD/agent-workspace-files-frontend.md)
- 交互流程: [agent-workspace-files](../06-交互与流程/agent-workspace-files.md)
- 测试验收: [agent-workspace-files](../08-测试验收/agent-workspace-files.md)
- 决策记录: [agent-workspace-files-decisions](../10-决策记录/agent-workspace-files-decisions.md)

## 1. 范围与边界

外部 API 按认证 surface 分离：

```text
Preview Console: /console/api/agent/{agent_id}/preview/workspace
Published Web:   /api/agent/workspace
```

Preview 与 Published 共用下述资源 schema，但分别由 Console 编辑者认证和 Published Web App 终端用户认证承载。服务端必须从路由与认证上下文确定 `RuntimeRole.PREVIEW` 或 `RuntimeRole.PUBLISHED`，并解析到永久隔离的物理 Workspace。浏览器只提供 Workspace 相对路径和操作参数，不得指定或切换 surface、tenant、app、agent、role、node URL、instance ID、generation 或宿主机根路径。Published 的 App identity 来自 Web passport，所有已认证且可访问该 App 的终端用户通过后开放完整 CRUD。

Node 内部请求必须携带可信 `instance_id + generation`，用于拒绝旧实例请求。Console contract 不暴露这两个字段。

## 2. 共享操作契约

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/capabilities` | 返回当前认证 surface 的 Workspace 能力 `{file_max_bytes}` |
| GET | `/entries?path=&cursor=&limit=` | 列出目录直接子项 |
| GET | `/file?path=` | 读取文件 metadata |
| GET | `/raw?path=` | 读取原始文件 bytes |
| PUT | `/file` | 新建或保存文本文件 |
| POST | `/upload` | multipart 上传一个文件到指定父目录 |
| POST | `/directory` | 新建目录 |
| DELETE | `/file?path=` | 删除文件或 symlink |
| DELETE | `/directory?path=&recursive=false` | 删除目录 |
| POST | `/rename` | 同一父目录重命名 |
| POST | `/move` | 移动文件或目录 |

搜索不属于本期 API：不得增加 search endpoint，也不得用客户端递归调用 `/entries` 模拟搜索。

## 3. 数据结构

```ts
type WorkspaceEntryType = 'file' | 'directory' | 'symlink' | 'other'

type WorkspaceEntry = {
  path: string
  name: string
  type: WorkspaceEntryType
  size: number | null
  mtime: number | null
  revision: string | null
}

type WorkspaceListResponse = {
  path: string
  entries: WorkspaceEntry[]
  next_cursor: string | null
  truncated: boolean
}

type WorkspaceReadResponse = {
  path: string
  name: string
  type: WorkspaceEntryType
  binary: boolean
  media_type: string
  editable: boolean
  size: number
  mtime: number
  revision: string
  truncated: boolean
}

// GET /raw 返回原始 bytes，不使用 JSON/base64。
// 响应头：ETag: "<revision>"、Cache-Control: private, no-cache、
// X-Content-Type-Options: nosniff；If-None-Match 命中时返回 304。

type WorkspaceWriteRequest = {
  path: string
  content: string
  expected_revision?: string | null
  create_only?: boolean
}

type WorkspaceCreateDirectoryRequest = {
  path: string
  parents?: boolean
}

type WorkspaceRenameRequest = {
  path: string
  new_name: string
  overwrite?: boolean
}

type WorkspaceMoveRequest = {
  source: string
  destination: string
  overwrite?: boolean
}

type WorkspaceDeleteResponse = {
  deleted: true
}
```

write、upload、mkdir、rename、move 成功均返回新的 `WorkspaceEntry`。

`POST /upload` 使用 `multipart/form-data`：`file` 为必填文件 part，`parent_path` 为必填字符串且空字符串表示 Workspace 根。服务端使用上传文件 basename 与父目录安全拼接，单文件最大值由 `AGENT_WORKSPACE_FILE_MAX_BYTES` 决定（单位 bytes，默认 15728640），固定 `create_only=true`，同名目标返回 409，不覆盖现有文件。多文件由前端逐文件请求并汇总结果；不提供外部目录递归上传。文本写入按 UTF-8 编码后的字节数检查同一上限。

`revision` 是不透明 token，客户端不得解释其格式或假定为内容 MD5。后端一期可以不强制 `expected_revision`，但字段和 409 错误先稳定下来。

## 4. 路径规则

- 使用 `/` 分隔的相对 POSIX 路径。
- `path=""` 仅允许用于 list 根目录。
- 拒绝绝对路径、NUL、反斜杠、`.`、`..`、空 segment。
- `new_name` 只能是单个 basename，不得含 `/`。
- destination 表示完整目标相对路径。
- Workspace 根不可删除、重命名或移动。
- `.claude/` 不在本契约范围。

## 5. 操作语义

### list

- 只返回直接子项，不递归。
- 目录优先，其次文件；同类按名称稳定排序。
- `limit` 有服务端最大值；目录过大通过 opaque cursor 分页。
- 客户端必须将 `next_cursor` 用于下一页，并在 `truncated=true` 时保留未完整加载提示；切换目录时取消或忽略旧请求。
- cursor 只能用于同一 surface、identity 和 path，不得跨上下文复用。

### read

- 只读取普通文件。
- 二进制返回 `binary=true, text=null`。
- 超限响应不得提供可被再次保存的截断文本；`truncated=true` 仅用于预览状态。

### write

- `create_only=true` 时目标存在返回 409。
- `expected_revision` 不匹配返回 409。
- 成功后返回新 metadata/revision。
- 写入失败不得破坏原文件。

### directory

- mkdir 默认 `parents=false`。
- 删除非空目录且 `recursive=false` 返回 409。
- `recursive=true` 必须明确传入；操作幂等策略由后端实现，但根目录永远拒绝。

### rename/move

- 默认 `overwrite=false`。
- rename 仅更改 basename。
- move 禁止目录移入自身或后代。
- 本地实现可原子 rename；公共 API 不承诺未来 S3 后端具备跨 key 原子性。

## 6. Node 内部 API

Node 路由与外部操作一一对应，但每个请求额外携带：

```json
{
  "instance_id": "uuid",
  "generation": 12
}
```

GET/DELETE 可通过 query 或内部 header 传递，PUT/POST 可放 body；具体形式由 Node Client 固定。Node Surface 必须在取得 Store 前校验两者，与当前实例不一致时拒绝。

Node response 使用与外部 API 相同的领域字段；Console/Web Controller 只负责映射，不重新扫描文件系统或组装 metadata。

## 7. maintenance 动作矩阵

| 操作 | maintenance |
|---|---|
| list/read/stat | 允许 |
| delete file/directory | 允许，用于释放空间 |
| write/create directory | 禁止 |
| rename/move | 禁止 |

整体恢复、清空、快照切换不属于本契约，走独立生命周期操作。

## 8. 错误契约

| HTTP | code | 场景 |
|---:|---|---|
| 400 | `workspace_invalid_path` | 路径格式非法或越界 |
| 400 | `workspace_root_operation_forbidden` | 对根执行敏感操作 |
| 404 | `workspace_entry_not_found` | 文件或目录不存在 |
| 404 | 既有资源隐藏错误 | owner chain 不匹配 |
| 409 | `workspace_entry_exists` | 目标已存在且不允许覆盖 |
| 409 | `workspace_entry_type_conflict` | 文件/目录类型不匹配 |
| 409 | `workspace_directory_not_empty` | 未声明递归删除非空目录 |
| 409 | `workspace_revision_conflict` | expected revision 不匹配 |
| 409 | 既有 stale instance/generation | Node 实例 fencing 失败 |
| 413 | `workspace_file_too_large` | 文件超过读写上限 |
| 413 | `workspace_quota_exceeded` | Workspace 配额超限 |
| 422 | `workspace_operation_unsupported` | 后端不支持该语义 |
| 423 | `workspace_readonly` | maintenance 下禁止的写操作 |

## 9. 安全与审计

- Preview Console 鉴权后执行完整 tenant → agent → app owner chain并校验编辑权限；Published Web API 从 passport 取得 App 与终端用户，校验 tenant/App 访问关系，后者无读写权限分级，统一提供完整 CRUD。未发布、未知或越权目标遵循资源隐藏语义。
- 服务端将 runtime role 与认证 identity 纳入授权、路由及审计上下文；客户端 query key 同样必须包含 surface 与不泄露凭据的 Workspace cache identity。不同终端用户访问同一 Published App 时仍指向同一生产 Workspace。
- Node 根据可信 surface/instance/generation 解析根目录，禁止请求提供绝对根路径；Preview/Published 物理根与 mount 永久隔离。
- 发布/重发仅更新配置，不调用任何 Workspace 文件 API，不复制、覆盖、合并或回流文件。
- 所有 source/destination 都执行 containment 与 symlink 安全策略。
- 审计记录动作、主体、App、role、相对路径、recursive/overwrite 和结果，不记录文件内容。
- 不在 URL 中手工拼接未经编码的路径；Client 使用 query params/JSON body。
