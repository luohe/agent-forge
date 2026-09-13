# Agent Workspace 文件与目录管理 — 前端 TRD

> 状态: 已完成（Shell、raw Blob、Headless Tree Explorer、右键菜单、拖拽移动与桌面文件上传已落地；真实链路验收待做） | 日期: 2026-09-13

## 关联文档

- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 后端 TRD: [agent-workspace-files-backend](./agent-workspace-files-backend.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 交互流程: [agent-workspace-files](../06-交互与流程/agent-workspace-files.md)
- 决策记录: [agent-workspace-files-decisions](../10-决策记录/agent-workspace-files-decisions.md)

## 1. 概述

在 Agent v2 Preview 与 Published 中复用同一个 VS Code 风格常驻双栏 Workspace Shell：左侧模块/文件树，右侧内容区，并提供浏览、查看、编辑保存、创建、删除、重命名和移动。Published 中所有已认证且可访问 App 的终端用户拥有完整 CRUD。

复用现有 Monaco 与 Dify 设计系统，不新增编辑器依赖。Workspace 操作不接入 Session/HITL SSE；mutation 成功后按目录粒度刷新查询。搜索入口保持可见但禁用，tooltip 标注“暂不支持”，本期不绑定 API、快捷键或递归模拟。

## 2. 现状与改造原则

现有 `working-directory-panel` 已包含文件树、面包屑和部分预览形态，但调用的是已删除的 sandbox contract，且入口未启用。改造遵循：

- 保留可复用的展示和导航组件，替换悬空数据源。
- API 类型使用新 Workspace contract，不继续传播 `Sandbox*` 命名。
- 请求状态交给 React Query；组件只组合用例，不隐藏网络副作用。
- Workspace 使用 `@headless-tree/core` / `@headless-tree/react` 作为无样式交互状态机，复用 dify-ui FileTree 视觉原语和 ContextMenu；现有 `AgentFileTree` 保留给其他业务，不与 Workspace 的展开、焦点和 ARIA 状态混用。
- 文件树以目录为查询单元，懒加载且分页，避免每次操作递归拉取整棵树；遵守服务端分页上限，切换目录/翻页时取消过期请求并正确呈现 `truncated`。
- Preview/Published 共用组件但不共用缓存；所有 query key 必须包含 `surface` 与访问 `identity`。
- 不把文件事件混入聊天 reducer 或 HITL SSE。

## 3. 组件结构

建议结构：

```text
workspace-shell/
├── workspace-shell.tsx
├── module-switcher.tsx
├── session-sidebar.tsx
├── files-sidebar.tsx
├── file-editor.tsx
├── workspace-actions.tsx
├── workspace-move-dialog.tsx
├── workspace-delete-dialog.tsx
├── search-placeholder.tsx
└── hooks/
    ├── use-workspace-directory.ts
    └── use-workspace-file.ts
```

Preview 与 Published 各保留薄 wrapper，仅负责注入 `sessionTransport`、`workspaceTransport`、surface、Workspace cache identity 和展示信息。Workspace 文件操作不使用 Dialog：新建和重命名在树内行内完成，移动通过拖拽，删除及 dirty draft 使用树内/编辑区内确认条，桌面文件通过树顶部上传按钮或 foreign drop 上传。

## 4. 状态模型

- `activeModule`：`conversation | files | search`；搜索仅渲染禁用占位。
- `currentDirectory`：当前目录路径。
- `expandedDirectories`：展开节点集合。
- `focusedPath`：Explorer 当前聚焦文件或目录；点击树空白区域后清空。
- `selectedPath`：右侧当前打开文件；与 Explorer 焦点解耦，清空树焦点不关闭编辑器。
- `openFileMetadata`：binary、media type、editable、truncated、revision 等 metadata，不含正文。
- `rawBlob`：以 path + revision 为缓存键取得的原始内容。
- `baseline`：文本 Blob 解码后的编辑基线。
- `draft`：编辑器文本。
- `isDirty`：`draft !== baseline`。
- mutation 状态：由各操作 hook 管理，不使用一个全局 loading 布尔值。

切换文件、Agent、surface 或离开页面时，如果 `isDirty`，必须确认是否丢弃修改。会话/文件模块切换应保持各自状态与挂载；只有 Workspace identity 真正变化时才清空选中路径、展开状态、草稿和 dirty 状态，不能把 Preview 或某个用户上下文的草稿带入另一缓存上下文。

## 5. 数据请求与缓存

建议 query key：

```ts
['agent-workspace', surface, identity, agentId, 'directory', normalizedPath, cursor]
['agent-workspace', surface, identity, 'file', normalizedPath]
['agent-workspace', surface, identity, 'raw', normalizedPath, revision]
```

规则：

- 展开目录时懒加载直接子项，按 cursor 分页；目录切换、折叠或组件卸载时取消不再需要的请求。
- `truncated=true` 或存在 `next_cursor` 时展示“加载更多”，不得误报完整目录。
- mutation 成功后只 invalidate 同 surface、同 identity 下受影响的父目录和文件 query。
- rename/move/delete 后清理旧路径的整棵目录与文件 query 子树，同时刷新源父目录和目标父目录；不能只删除精确命中的单个 key。
- delete 后若删除当前打开文件，清空编辑器；删除目录则折叠对应树节点。
- 不做长期客户端目录快照，手动刷新必须看到 Agent 在容器内产生的变化。

## 6. 交互

### 6.1 浏览和查看

- 文件夹点击展开/折叠；双击或面包屑进入目录。
- 文本文件使用 Monaco；语言按扩展名映射。
- 图片可使用只读预览。
- 二进制或超限文件显示 metadata 与不可编辑提示，不把截断内容误保存回原文件。

### 6.2 新建

- 顶部新增按钮以 Explorer 焦点推导父目录：目录焦点创建在该目录下，文件焦点创建在其父目录，无焦点创建在根目录；右键菜单沿用相同规则。
- 名称为空、包含 `/`、反斜杠或非法 segment 时前端即时提示；后端仍做权威校验。
- 创建冲突显示明确错误，不自动追加后缀。

### 6.3 保存

- 文本编辑采用 5 秒 debounce 自动保存，标题栏展示未保存、保存中、已保存和失败重试状态，不保留手动 Save 按钮。
- 自动保存携带 baseline revision；请求串行化，保存中产生的新编辑在当前请求完成后再次调度，旧响应不得覆盖新 draft。
- 保存成功更新 revision、清除对应 dirty 基线并刷新 metadata；失败保留 draft并允许主动重试。

### 6.4 重命名和移动

- 重命名只输入 basename。
- 移动通过 Headless Tree 的 pointer/keyboard DnD 将条目 reparent 到目标目录；第一期 `canReorder=false`，不做同级排序。
- DnD 禁止选择源目录自身或后代；mutation 成功后刷新源、目标父目录，失败时不提交树缓存变化。
- 目标已存在、目录移动到自身/后代等错误保持用户输入，便于修正。

### 6.5 删除

- 文件和空目录使用树内确认条，不打开 Dialog。
- 非空目录先以 `recursive=false` 删除；返回 `workspace_directory_not_empty` 后，树内确认条升级为显式递归删除确认。
- 递归确认必须显示相对路径和不可恢复提示。
- 不提供删除 Workspace 根的入口。

## 7. 错误呈现

| code | 前端行为 |
|---|---|
| `workspace_invalid_path` | 表单内提示路径非法 |
| `workspace_entry_not_found` | Toast，并刷新父目录 |
| `workspace_entry_exists` | 保留弹窗输入，提示名称冲突 |
| `workspace_directory_not_empty` | 提供显式递归删除确认 |
| `workspace_revision_conflict` | 保留 draft，提示刷新或覆盖；一期可不触发 |
| `workspace_readonly` | 显示 maintenance 只读提示 |
| `workspace_file_too_large` | 显示大小限制，不进入可编辑态 |
| `workspace_quota_exceeded` | 显示配额提示并建议删除文件 |
| stale/container gone | 刷新实例状态；不要归类为普通文件不存在 |

## 8. 与聊天和 HITL 的边界

- Workspace 是 Preview/Published 共用 Shell 的常驻模块，不以临时抽屉或仅 Preview Composer 附件存在；左侧选择联动右侧内容。
- 不修改聊天消息 reducer 保存 Workspace 数据。
- 不依赖 Session ID；同一 App、同一 surface 的不同 Session 看到该 surface 的同一 Workspace，Preview 与 Published Session 永不共享 Workspace。
- 不订阅 HITL SSE。第一期通过 mutation invalidate 和用户手动刷新保证可见性。
- 后续若需要 Agent 文件变更实时通知，新增独立 Workspace version/event 通道。

## 9. 修改清单

- 将现有 Workspace Dialog 半成品的数据 hooks、Monaco、dirty guard 和 mutation 行为迁移到常驻 Shell，移除 Header/Dialog 主入口。
- 从现有 Session Chat 中拆出单一 runtime/controller owner、Session 左栏和 Conversation 右侧 surface，避免重复 Session、SSE 或 HITL 状态。
- Preview 与 Published 分别注入 Console Workspace transport 和 Published Web Workspace transport；共享组件不直接依赖任一认证方式。
- 新增 Workspace 专用 `WorkspaceExplorerTree`，Headless Tree 管理展开、selection、focus、F2 rename 和 DnD；React Query 与 transport 管理服务端事实和 mutation，不新增动作 Dialog。
- 外部桌面多文件拖入按文件逐个调用 authenticated Workspace upload；目录拖入不递归展开，失败按批次汇总提示。
- 使用 regenerated Console/Web API types/client，移除本功能对残留 sandbox 类型的引用。
- 删除旧 `useWorkspaceFilesPanel` 和 Header 工作目录接线，但不误删其他 workflow sandbox panel。
- 增加共享 Shell、组件和 hooks 测试。

## 10. 测试

- Preview/Published Shell 一致性、常驻双栏布局及 surface/identity 缓存隔离。
- 文件树排序、懒加载、分页边界、请求取消、`truncated`、刷新和空目录。
- 搜索入口可见、禁用、tooltip 正确，且无 API 调用、快捷键和递归模拟。
- pending 状态防重复提交、焦点管理、键盘导航、可读标签和只读态。
- 文本/图片/二进制/超限预览。
- dirty 状态、切换文件和关闭面板确认。
- 创建文件和目录的成功、非法名称和冲突。
- 保存成功、失败和 revision 冲突。
- rename/move 成功及错误恢复。
- 文件、空目录、非空目录递归删除确认。
- maintenance、quota、stale instance 错误呈现。
- 确认 Workspace 操作不触发聊天/HITL transport。
