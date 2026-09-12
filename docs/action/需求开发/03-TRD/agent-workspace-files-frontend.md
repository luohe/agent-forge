# Agent Workspace 文件与目录管理 — 前端 TRD

> 状态: 已确认 | 日期: 2026-09-12

## 关联文档

- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 后端 TRD: [agent-workspace-files-backend](./agent-workspace-files-backend.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 交互流程: [agent-workspace-files](../06-交互与流程/agent-workspace-files.md)
- 决策记录: [agent-workspace-files-decisions](../10-决策记录/agent-workspace-files-decisions.md)

## 1. 概述

在 Agent v2 Preview 中启用 Workspace 文件管理抽屉，基于现有工作目录面板重建数据层，并扩展为完整的文件与目录管理：浏览、查看、编辑保存、创建、删除、重命名和移动。

复用现有 Monaco 与 Dify 设计系统，不新增编辑器依赖。Workspace 操作不接入 Session/HITL SSE；mutation 成功后按目录粒度刷新查询。

## 2. 现状与改造原则

现有 `working-directory-panel` 已包含文件树、面包屑和部分预览形态，但调用的是已删除的 sandbox contract，且入口未启用。改造遵循：

- 保留可复用的展示和导航组件，替换悬空数据源。
- API 类型使用新 Workspace contract，不继续传播 `Sandbox*` 命名。
- 请求状态交给 React Query；组件只组合用例，不隐藏网络副作用。
- 文件树以目录为查询单元，避免每次操作递归拉取整棵树。
- 不把文件事件混入聊天 reducer 或 HITL SSE。

## 3. 组件结构

建议结构：

```text
preview/
├── workspace-files-panel.tsx
├── workspace-file-tree.tsx
├── workspace-file-editor.tsx
├── workspace-file-actions.tsx
├── workspace-move-dialog.tsx
├── workspace-delete-dialog.tsx
└── hook/
    ├── use-workspace-files-panel.tsx
    ├── use-workspace-directory.ts
    └── use-workspace-file.ts
```

迁移现有 `working-directory-panel.tsx` 和 `use-working-directory-panel.tsx`，避免新旧两套组件长期并存。Breadcrumb 可继续复用并改为 Workspace contract。

## 4. 状态模型

- `currentDirectory`：当前目录路径。
- `expandedDirectories`：展开节点集合。
- `selectedPath`：当前选中文件或目录。
- `openFile`：内容、binary、truncated、revision、metadata。
- `draft`：编辑器文本。
- `isDirty`：`draft !== openFile.text`。
- mutation 状态：由各操作 hook 管理，不使用一个全局 loading 布尔值。

切换文件、关闭面板或离开页面时，如果 `isDirty`，必须确认是否丢弃修改。

## 5. 数据请求与缓存

建议 query key：

```ts
['agent-workspace', agentId, 'directory', normalizedPath]
['agent-workspace', agentId, 'file', normalizedPath]
```

规则：

- 展开目录时懒加载直接子项。
- mutation 成功后只 invalidate 受影响的父目录和文件 query。
- rename/move 后清理旧路径 query，预取或刷新新路径。
- delete 后若删除当前打开文件，清空编辑器；删除目录则折叠对应树节点。
- 不做长期客户端目录快照，手动刷新必须看到 Agent 在容器内产生的变化。

## 6. 交互

### 6.1 浏览和查看

- 文件夹点击展开/折叠；双击或面包屑进入目录。
- 文本文件使用 Monaco；语言按扩展名映射。
- 图片可使用只读预览。
- 二进制或超限文件显示 metadata 与不可编辑提示，不把截断内容误保存回原文件。

### 6.2 新建

- 在当前目录或目标目录菜单中新建文件/文件夹。
- 名称为空、包含 `/`、反斜杠或非法 segment 时前端即时提示；后端仍做权威校验。
- 创建冲突显示明确错误，不自动追加后缀。

### 6.3 保存

- 保存按钮仅在文本可编辑且 dirty 时启用。
- 保存携带读取时返回的 revision 字段；一期后端可不强制，但前端 contract 保留。
- 保存成功更新 revision、清除 dirty 并刷新父目录 metadata。
- 保存失败保留 draft。

### 6.4 重命名和移动

- 重命名只输入 basename。
- 移动通过目录选择器选择目标父目录，不允许任意输入宿主机路径。
- 目标已存在、目录移动到自身/后代等错误保持用户输入，便于修正。

### 6.5 删除

- 文件和空目录使用普通确认弹窗。
- 非空目录返回 `workspace_directory_not_empty` 后，允许用户发起显式递归删除。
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

- 面板入口可位于 Preview Composer 附近，但数据和状态独立。
- 不修改聊天消息 reducer 保存 Workspace 数据。
- 不依赖 Session ID；同一 App 的不同 Session 看到同一 Workspace。
- 不订阅 HITL SSE。第一期通过 mutation invalidate 和用户手动刷新保证可见性。
- 后续若需要 Agent 文件变更实时通知，新增独立 Workspace version/event 通道。

## 9. 修改清单

- 改造/重命名现有 working-directory panel 和 hook。
- 启用 Composer 中 Workspace 面板入口。
- 新增 Workspace query/mutation hooks 和操作弹窗。
- 复用现有 Monaco 封装。
- 使用 regenerated console API types/client，移除本功能对残留 sandbox 类型的引用。
- 增加组件和 hooks 测试。

## 10. 测试

- 文件树排序、懒加载、刷新和空目录。
- 文本/图片/二进制/超限预览。
- dirty 状态、切换文件和关闭面板确认。
- 创建文件和目录的成功、非法名称和冲突。
- 保存成功、失败和 revision 冲突。
- rename/move 成功及错误恢复。
- 文件、空目录、非空目录递归删除确认。
- maintenance、quota、stale instance 错误呈现。
- 确认 Workspace 操作不触发聊天/HITL transport。
