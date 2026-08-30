# Agent Workspace 文件 CRUD — 后端 TRD

> 状态: 草稿 | 日期: 2026-08-30

## 关联文档

- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 前端 TRD: [agent-workspace-files-frontend](./agent-workspace-files-frontend.md)
- 后端地基决策: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)

## 概述

重建 workspace 文件 CRUD 的后端链路：新增 console 路由（4 端点）→ 给 `node_agent_client` 加 4 个网关方法 → node surface 补 read/write 两端点 → 复用 `local_file_store`。第一期 list/read/write/delete，scope 固定 workspace。**store 底层已有能力，主要工作是接通中间两层 + 组装 read 的结构化响应。**

## 模块结构

```
api/controllers/console/agent/preview_sessions.py（或新 preview_workspace.py）
  └─ ★新增 4 个 Resource: WorkspaceFilesApi(GET list / PUT write / DELETE) + WorkspaceFileReadApi(GET read)
api/core/agent_sdk/adapters/node_agent_client.py
  ├─ _Transport Protocol (:22-26)  ← ★补 delete(url)
  └─ ★新增 list_files / read_file / write_file / delete_file
api/core/agent_sdk/node/http_surface.py
  ├─ _files_list (:149，现有，复用)
  ├─ _files_delete (:171，现有，复用)
  ├─ ★新增 _files_read（组装 binary/size/truncated）
  └─ ★新增 _files_write（非 upload 直写）
api/core/agent_sdk/node/local_file_store.py  ← 不改（list/read/write/delete + containment 已有）
```

## 核心设计

### 层 1：local_file_store（不改，复用）

现有签名（`local_file_store.py:57-82`）：
```python
def list(self, rel_dir: str) -> list[str]        # :57 返回 entry.name 列表
def read(self, rel_path: str) -> bytes           # :63 裸 bytes
def write(self, rel_path, content: bytes, *, mode=...) -> None  # :66，maintenance 禁写 :67-68
def delete(self, rel_path: str) -> None          # :74
```
containment（`resolve` :43-55）：拒绝绝对路径、`../`、symlink 逃逸。**全部复用，不改。**

> **缺口 1（本期在上层补，不改 store）**：`list` 只返回 name（无 type/size/mtime）；`read` 只返回 bytes（无 binary/size/truncated）。这些结构化字段在 **node surface 层组装**（旧 sandbox controller 曾做，已删）。

### 层 2：node http_surface（补 read/write）

- **`_files_read`（新）**：query `path` + `scope=workspace` → `store.read(rel)` 得 bytes → 组装 `WorkspaceReadResponse`：
  - `binary`：尝试 UTF-8 decode，失败则 `binary=true, text=null`。
  - `size`：`len(bytes)`。
  - `truncated`：若超大小上限，截断并标记（上限值见下）。
- **`_files_write`（新）**：body `{path, content}` + scope → `store.write(rel, content.encode())` → `WorkspaceWriteResponse{path, size}`。maintenance 由 store 抛 `PermissionError`，surface 翻译 409/423。
- **`_files_list`（复用 :149）**：现只返回 name；**需增强返回 type/size/mtime**（`WorkspaceFileEntry`）——在 surface 用 `os.scandir`/`stat` 补齐（store 的 `list` 可保持不变，surface 直接 scandir，或给 store 加 `list_detailed`）。TRD 建议 surface 层 scandir，避免动 store。
- 路由注册（:211-213 追加）：
  ```python
  app.router.add_get("/nodes/apps/{app_id}/files/read", _files_read)   # 新
  app.router.add_put("/nodes/apps/{app_id}/files", _files_write)       # 新
  ```

### 层 3：node_agent_client（补 4 方法 + Transport.delete）

照现有 `_url` + `_transport` 模式（`node_agent_client.py:36/97`）：
```python
def list_files(self, app_id, path):     return self._transport.get(self._url(app_id, f"/files?scope=workspace&path={path}"))
def read_file(self, app_id, path):      return self._transport.get(self._url(app_id, f"/files/read?scope=workspace&path={path}"))
def write_file(self, app_id, path, content: bytes):  return self._transport.put(self._url(app_id, "/files"), {...})
def delete_file(self, app_id, path):    return self._transport.delete(self._url(app_id, f"/files?scope=workspace&path={path}"))
```
`_Transport` Protocol（:22-26）**补 `delete(url)` + `put(url, json)`**（当前只有 get/post/upload/stream_post）。或 write 复用 `post`、delete 复用 `post` 带 method 参数——TRD 建议补 delete/put 保持 REST 语义清晰。

### 层 4：console controller（新 4 端点）

照 `PreviewSessionFilesApi`（:311-330）模式：`_require_app_id`（owner chain）→ `_resolve_serviceable`（409 翻译）→ `build_node_client(node_id)` → 调对应 `client.*_file(s)` → 返回 dict + status。错误经既有 HTTPError 翻译 + 新增 `invalid_path`（400）/`file_not_found`（404）/`maintenance_readonly`（409/423）。

### 数据流

```
浏览器 → console GET/PUT/DELETE /preview/workspace/files
  → owner chain + serviceable 校验
  → node_agent_client.{list,read,write,delete}_file
  → node surface（组装结构化响应）
  → local_file_store（containment 校验 + 读写）
```

## 修改清单

| 文件 | 变更 | 原因 |
|------|------|------|
| `preview_sessions.py`（或新 `preview_workspace.py`） | 新增 4 个 Resource（list/read/write/delete） | 重建 console 路由 |
| `node_agent_client.py` | `_Transport` 补 delete/put；加 4 网关方法 | 接通网关层 |
| `http_surface.py` | 新增 `_files_read`/`_files_write`；`_files_list` 补 type/size/mtime；注册路由 | 补 surface 缺口 + 结构化响应 |
| `local_file_store.py` | **不改**（或按需加 `list_detailed`） | 底层已够 |
| node surface 的 HTTP transport 实现 | 补 delete/put 方法（Protocol 落地方） | 支持新方法 |
| 契约重新生成 | 删残留 `sandbox` 契约，生成 `Workspace*` | 前端类型对齐 |
| 后端单测 | 新增：4 操作 + 安全（路径逃逸/租户越界/maintenance 禁写/超大文件） | 验收 |

## 配置变更

- **文件大小上限**（新）：read/write 的字节上限（防超大文件撑爆内存/响应）。建议配置项 `AGENT_WORKSPACE_FILE_MAX_BYTES`，默认值 TRD 评审定（如 1MB 文本）。走 `configs.dify_config`。
- 无 DB migration（文件在容器 store，不入库）。

## 验证方式

- **单测**（仓库根 `uv run --project api pytest api/tests/unit_tests/core/agent_sdk/... api/tests/unit_tests/controllers/console/agent/...`）：
  - store 层：list/read/write/delete 正常路径（已有测试可参考）。
  - **安全**：`resolve` 拒绝 `../`/绝对路径/symlink；maintenance 态 write 抛 PermissionError；超大文件截断/拒绝。
  - surface 层：`_files_read` 的 binary/text/truncated 组装；`_files_write` 写回。
  - controller 层：owner chain 越权 404、serviceable 409、越界 400。
- **格式/类型**：`dev/reformat`、`dev/ty-check`（或 `dev/pyrefly-check-local api/core/agent_sdk`）。
- integration 默认 CI-only。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| 写入面全新，安全漏洞（目录逃逸/越权写） | 高危：跨租户改文件 | 全链路复用 store containment + owner chain；**安全测试为验收必过项**；code review 走 `/tenant-boundary-review` |
| read 无大小上限，超大文件 OOM | 服务不稳 | 加 `AGENT_WORKSPACE_FILE_MAX_BYTES`，surface 层截断 + truncated 标记 |
| `_files_list` 补 stat 性能（大目录） | 列目录慢 | 复用现有懒加载（前端逐层展开）；大目录 truncated |
| 残留 sandbox 契约与新 workspace 契约并存混淆 | 打到已删 404 | 删残留契约 + regen；前端同步切新路由 |
| maintenance 态语义（禁写但可读） | 编辑保存失败无提示 | 明确 409/423 + 前端提示"实例维护中，暂不可写" |
| OpenAPI regen 本地阻塞（libmagic 缺失，上游提及） | 契约生成不了 | 参考 `session-transport.ts` 的手写 exception 先行，regen 恢复后迁移 |

## 待核实项（实现前回查）

- node surface 的 HTTP transport 具体实现类（Protocol 的生产落地方），补 delete/put 的位置。
- `_files_list` 补 type/size/mtime：surface 层 scandir vs 给 store 加 `list_detailed` 的取舍。
- 旧 sandbox controller（commit `0166bb8` 前）组装 read 结构的逻辑，作参考（但以当前 store 为准）。
- 文件大小上限默认值 + 超限是拒绝（413）还是截断（truncated）。
- console 路由放进 `preview_sessions.py` 还是新建 `preview_workspace.py`（后者更清晰，文件已大）。
- 文档不等同代码事实：实现前回查上述文件当前实现。
