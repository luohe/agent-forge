# Agent Workspace 文件 CRUD 接口契约

> 状态: 草稿 | 日期: 2026-08-30 | 范围: agent-v2 preview workspace 文件管理（list/read/write/delete）

## 关联文档

- 需求来源: [agent-workspace-files](../01-需求池/agent-workspace-files.md)
- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- TRD: [后端](../03-TRD/agent-workspace-files-backend.md) / [前端](../03-TRD/agent-workspace-files-frontend.md)
- 上游 session 契约: [claude-agent-sdk-client-migration-session-contract](./claude-agent-sdk-client-migration-session-contract.md)

---

## 1. 契约范围

规范 workspace 文件四项操作（list/read/write/delete）的 console API 端点、数据结构，及贯穿 console→node→store 三层的映射。

**命名决策**：新端点走 **`/agent/{agent_id}/preview/workspace/files`**（语义与「workspace 工作目录」一致），**不复用**已删除的 `sandbox` 路由命名。`types.gen` 里残留的 `/agent/{id}/sandbox/*` 契约（`GetAgentByAgentIdSandboxFiles*`）删除、重新生成为 `Workspace*`。数据结构字段沿用残留的 `SandboxReadResponse`/`SandboxFileEntryResponse` 形状（恰是目标），仅重命名为 `WorkspaceFile*`。

> 待评审：若倾向复用 `sandbox` 命名（改动小）而非另起 `workspace`，在此调整；本契约默认 `workspace`。

## 2. 端点（console 面向，全新/重建）

基路径 `/console/api/agent/{agent_id}/preview/workspace/files`：

| 方法 | 路径 | 操作 | 请求 | 响应 |
|---|---|---|---|---|
| `GET` | `.../files?path={dir}` | list 目录 | query `path`（相对，默认根） | `WorkspaceListResponse` |
| `GET` | `.../files/read?path={file}` | read 内容 | query `path` | `WorkspaceReadResponse` |
| `PUT` | `.../files?path={file}` | write（创建/覆盖） | body `{path, content}` | `WorkspaceWriteResponse` |
| `DELETE` | `.../files?path={file}` | delete | query `path` | `WorkspaceDeleteResponse` |

> 鉴权：全部四装饰器 `setup_required/login_required/account_initialization_required/with_current_user` + `_require_app_id`（owner chain，越权 404）+ `_resolve_serviceable`（Unavailable/Maintenance/Initializing → 409）。照 `PreviewSessionFilesApi`（`preview_sessions.py:311`）模式。

## 3. 数据结构

字段沿用残留契约形状（`types.gen` :433-1036），重命名：

```ts
WorkspaceFileEntry {
  name: string
  type: 'dir' | 'file' | 'symlink' | 'other'
  size?: number | null
  mtime?: number | null
}
WorkspaceListResponse {
  path: string                    // 当前列出的目录（相对 workspace 根）
  entries: WorkspaceFileEntry[]
  truncated?: boolean             // 目录过大截断
}
WorkspaceReadResponse {
  path: string
  binary: boolean                 // 二进制文件 text=null
  text?: string | null
  size?: number | null
  truncated: boolean              // 大文件截断
}
WorkspaceWriteResponse {
  path: string
  size: number
}
WorkspaceDeleteResponse {
  deleted: boolean
}
```

> **注意**：`local_file_store.read` 只返回裸 `bytes`（无 binary/size/truncated）。`WorkspaceReadResponse` 的 binary/size/truncated 语义**在 node surface 或 console controller 层组装**（这是删掉的旧 sandbox controller 曾做的事，需重建）——见后端 TRD。

## 4. 全链路映射（三层）

```
console API (新端点 /preview/workspace/files)
  → node_agent_client (新方法 list_files/read_file/write_file/delete_file)
  → node http_surface (GET/PUT + 现有 DELETE，scope=workspace)
  → local_file_store (list/read/write/delete，路径 containment)
```

| console 端点 | node_agent_client 方法 | node surface | store |
|---|---|---|---|
| GET list | `list_files(app_id, path)` → `_transport.get` | `_files_list`（现有，scope=workspace） | `list(rel_dir)` |
| GET read | `read_file(app_id, path)` → `_transport.get` | **新增** `_files_read`（组装 binary/size/truncated） | `read(rel_path)` |
| PUT write | `write_file(app_id, path, content)` → `_transport.put/post` | **新增** `_files_write` | `write(rel_path, content)` |
| DELETE | `delete_file(app_id, path)` → `_transport.delete` | `_files_delete`（现有） | `delete(rel_path)` |

**scope**：node surface 用 scope 前缀区分 workspace/claude。本契约固定 `scope=workspace`；`.claude/` 配置目录本期不开放（PRD 非目标）。

## 5. 安全规范（强制，全链路）

| 规则 | 实现层 | 说明 |
|---|---|---|
| 路径 containment | `local_file_store.resolve`（:43-55，已有） | 拒绝绝对路径、`../`、symlink 逃逸（`PathOutsideApp`）；越界 → 400 |
| 租户 owner chain | console `_require_app_id`（已有） | agent→app owner 校验，越权 → 404 |
| maintenance 禁写 | `local_file_store.write`（:67-68，已有） | maintenance 态 write → `PermissionError` → 409/423 |
| 文件大小上限 | **待定（store 当前无限制）** | write/read 需加大小上限,防超大文件撑爆——TRD 定阈值 |

> `_Transport` Protocol（`node_agent_client.py:22-26`）当前有 get/post/upload，**缺 `delete`**——write/delete 端点需给 Protocol 补 `delete`（或 write 复用 post）。见后端 TRD。

## 6. 错误码

| 场景 | HTTP | code |
|---|---|---|
| 路径越界 | 400 | `invalid_path` |
| app 不属当前租户 | 404 | （owner chain 既有） |
| 实例不可用/维护/初始化中 | 409 | `app_instance_*`（既有翻译） |
| maintenance 态写 | 409 或 423 | `maintenance_readonly`（新，待定） |
| 文件不存在（read/delete） | 404 | `file_not_found` |
| 超大文件 | 413 | `file_too_large`（若加大小上限） |

## 7. 待核实项（实现前回查）

- `_Transport` 补 `delete` vs write/delete 复用 post 的取舍（后端 TRD 定）。
- node surface `_files_read`/`_files_write` 组装 binary/size/truncated 的确切逻辑（旧 sandbox controller 已删，需重建——查 git 历史 commit `0166bb8` 前的实现作参考，但以当前 store 能力为准）。
- 契约重新生成流程（OpenAPI regen，注意上游提到本地 libmagic 缺失可能阻塞 regen）。
- 文件大小上限阈值与截断行为。
