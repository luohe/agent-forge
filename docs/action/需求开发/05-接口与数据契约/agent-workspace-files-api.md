# Agent Workspace 文件与目录管理 — 接口契约

> 状态: 已确认 | 日期: 2026-09-12 | 范围: Agent v2 Preview Workspace

## 关联文档

- 需求来源: [agent-workspace-files](../01-需求池/agent-workspace-files.md)
- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- TRD: [后端](../03-TRD/agent-workspace-files-backend.md) / [前端](../03-TRD/agent-workspace-files-frontend.md)
- 交互流程: [agent-workspace-files](../06-交互与流程/agent-workspace-files.md)
- 测试验收: [agent-workspace-files](../08-测试验收/agent-workspace-files.md)
- 决策记录: [agent-workspace-files-decisions](../10-决策记录/agent-workspace-files-decisions.md)

## 1. 范围与边界

Console 基路径：

```text
/console/api/agent/{agent_id}/preview/workspace
```

浏览器只提供 Workspace 相对路径和操作参数。tenant、app、role、node URL、instance ID 和 generation 均由服务端 owner chain 与实例解析获得。

Node 内部请求必须携带可信 `instance_id + generation`，用于拒绝旧实例请求。Console contract 不暴露这两个字段。

## 2. Console API

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/entries?path=&cursor=&limit=` | 列出目录直接子项 |
| GET | `/file?path=` | 读取文件 |
| PUT | `/file` | 新建或保存文件 |
| POST | `/directory` | 新建目录 |
| DELETE | `/file?path=` | 删除文件或 symlink |
| DELETE | `/directory?path=&recursive=false` | 删除目录 |
| POST | `/rename` | 同一父目录重命名 |
| POST | `/move` | 移动文件或目录 |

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
  binary: boolean
  text: string | null
  size: number
  mtime: number | null
  revision: string | null
  truncated: boolean
}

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

write、mkdir、rename、move 成功均返回新的 `WorkspaceEntry`。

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
- `limit` 有服务端最大值；目录过大通过 cursor 分页。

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

Node 路由与 Console 操作一一对应，但每个请求额外携带：

```json
{
  "instance_id": "uuid",
  "generation": 12
}
```

GET/DELETE 可通过 query 或内部 header 传递，PUT/POST 可放 body；具体形式由 Node Client 固定。Node Surface 必须在取得 Store 前校验两者，与当前实例不一致时拒绝。

Node response 使用与 Console 相同的领域字段；Console 只负责映射，不重新扫描文件系统或组装 metadata。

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

- Console 鉴权后执行完整 tenant → agent → app owner chain。
- Node 根据可信 instance/generation 解析根目录，禁止请求提供绝对根路径。
- 所有 source/destination 都执行 containment 与 symlink 安全策略。
- 审计记录动作、主体、App、role、相对路径、recursive/overwrite 和结果，不记录文件内容。
- 不在 URL 中手工拼接未经编码的路径；Client 使用 query params/JSON body。
