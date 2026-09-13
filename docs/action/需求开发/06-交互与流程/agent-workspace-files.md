# Agent Workspace 文件与目录管理 — 交互流程

> 状态: 已完成（Explorer 交互已落地；真实链路验收待做） | 日期: 2026-09-13

## 关联文档

- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 前端 TRD: [agent-workspace-files-frontend](../03-TRD/agent-workspace-files-frontend.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 测试验收: [agent-workspace-files](../08-测试验收/agent-workspace-files.md)

## 1. 入口与布局

Preview 与 Published 共用 VS Code 风格常驻双栏 Workspace Shell；Workspace 是左侧常驻模块，选择后联动右侧内容区，而不是临时抽屉：

```text
┌──────────────────────┬──────────────────────────────────┐
│ 文件树               │ 文件内容                         │
│ workspace/           │ src/main.py                      │
│ ├─ src/              │ ┌──────────────────────────────┐ │
│ │  └─ main.py        │ │ Monaco Editor                │ │
│ └─ output/           │ └──────────────────────────────┘ │
│                      │                 自动保存状态      │
└──────────────────────┴──────────────────────────────────┘
```

- 会话列表与文件树左栏宽度统一；由同一 Shell 折叠状态控制，不提供栏内独立折叠按钮。会话列表不再占用单独的顶部标题横幅，列表直接使用完整栏高。
- 点击非激活模块会切换模块并自动展开左栏；再次点击当前激活模块则收起，再次点击重新展开。当前模块按钮在展开和收起时都保持高亮。
- 左侧按目录懒加载，目录优先、同类按名称稳定排序。
- 右侧展示选中文件；未选择时展示引导空态。
- Headless Tree 负责树的展开、selection、focus、键盘导航、F2 重命名和 DnD；目录仅显示展开箭头，不显示 folder 图标。
- Explorer 焦点与右侧打开文件解耦；点击树空白区域清空树焦点和选中样式，但保留右侧编辑器。
- 文件与目录操作只通过树顶部图标按钮、右键菜单、行内输入和拖拽触发；树外不提供独立文件操作按钮，也不使用 Dialog。mutation pending 时禁用重复提交。
- 搜索入口保持可见但禁用，hover/focus tooltip 显示“暂不支持”；不响应搜索快捷键，不发 API，也不递归遍历目录模拟搜索。
- Preview/Published 使用一致组件，但各自物理 Workspace、状态和缓存永久隔离。

## 2. 浏览与刷新

1. 打开面板后请求 Workspace 根目录。
2. 展开目录时请求该目录的直接子项，不递归拉取整棵树；存在 `next_cursor`/`truncated` 时显示加载更多和未完整提示。
3. 切换目录、折叠节点或离开 surface 时取消/忽略旧请求；用户点击刷新时，仅使同 surface、同 identity 的当前目录及已打开文件查询失效并重新获取。
4. Agent 在容器内修改文件后，用户刷新即可看到变化；第一期不提供实时文件事件。
5. stale generation 或 Node 状态变化不能显示为“文件不存在”，应提示刷新运行实例状态。

## 3. 查看与编辑

### 文本文件

1. 点击文件后读取内容、metadata 和 revision。
2. Monaco 展示文本并按扩展名选择语言。
3. 用户编辑后标记 dirty，停止输入 5 秒后自动保存。
4. 标题栏显示“未保存 / 保存中 / 已保存 / 保存失败·重试”；保存成功更新 revision、清除对应 dirty 基线并刷新 metadata。
5. 保存失败保留 draft，允许重试或复制内容；保存期间的新编辑排入下一次自动保存。

### 未保存内容保护

存在 dirty 内容时，以下动作必须通过编辑区内确认条确认（不使用 Dialog）：

- 打开另一个文件；
- 切换会话/文件模块、surface、Agent 或离开页面；模块切换若保持编辑器挂载则无需重复确认；
- 删除、重命名或移动当前文件。

可选动作：继续编辑、丢弃修改；如果产品提供“保存后继续”，必须等待保存成功后再执行原动作。

### 二进制和超限文件

- 图片进入只读预览。
- 其他二进制显示类型、大小和不可编辑提示。
- 超限文件显示大小限制；不得把截断文本置于可保存编辑器，避免误覆盖原文件。

## 4. 新建

### 新建文件

1. 用户在当前或指定目录选择“新建文件”。
2. 输入 basename；前端即时检查空值、`/`、反斜杠和保留 segment。
3. 提交 create-only 请求。
4. 成功后刷新父目录并打开新文件；冲突时保留输入并提示同名目标存在。

### 新建目录

流程同上，默认只创建一层。不提供隐式递归创建；若后续开放 parents，必须作为显式高级操作。

## 5. 重命名与移动

### 重命名

- F2 或右键“重命名”在树行内输入新 basename，不允许输入路径。
- 默认不覆盖同名目标。
- 成功后刷新父目录，更新当前选择和打开文件路径。

### 移动

- 将文件或目录拖到目标目录完成 reparent；同时启用 Headless Tree keyboard DnD。服务端无同级 position，因此不支持 reorder。
- 不允许拖入源目录自身或后代；pending 时锁定重复提交，失败时保持服务端和树结构不变。
- 默认不覆盖目标。
- 成功后刷新源父目录与目标父目录；当前打开文件继续指向新路径。

### 外部桌面文件上传

- 树顶部上传按钮上传到根目录；右键目录/条目上传到对应目录。
- 文件可直接从桌面拖到 root 或目标目录；多文件逐个请求并汇总成功/失败。
- 外部目录不递归读取；同名文件不覆盖。

## 6. 删除

### 文件和空目录

显示目标相对路径和不可恢复提示，确认后删除。

### 非空目录

1. 普通删除返回 `workspace_directory_not_empty`。
2. 前端展示递归删除二次确认，明确目标目录及其所有后代将被删除。
3. 用户再次确认后发送 `recursive=true`。
4. 成功后折叠并移除对应树节点；若当前文件位于其中，清空编辑器。

Workspace 根不显示删除、重命名或移动入口。

## 7. Surface 与发布语义

- Preview 与 Published 使用永久隔离的物理 Workspace；同一 surface 的 Node 与 Runner 共享 mount，不同 surface 不共享。
- Published 所有已认证且可访问 App 的终端用户均可执行完整 CRUD；无 App 访问权时按资源隐藏语义拒绝。
- 发布/重发只更新配置，不展示也不执行文件复制、覆盖、合并、同步或回流流程。
- 切换 surface 时清空当前选择与草稿，并使用包含 surface/identity 的独立 query cache。

## 8. 运行状态矩阵

| 状态 | list/read | delete | write/mkdir/rename/move | 交互 |
|---|---|---|---|---|
| Runner running | 允许 | 允许 | 允许 | 提示与 Agent 并发修改可能产生覆盖 |
| Runner stopped | 允许 | 允许 | 允许 | 不自动拉起 Runner；重启后可见修改 |
| App maintenance | 允许 | 允许 | 禁止 | 受限 mutation 模式：可浏览与删除释放空间，不称为严格只读 |
| Node unavailable | 失败 | 失败 | 失败 | 显示节点不可用和重试入口 |
| stale generation | 失败 | 失败 | 失败 | 刷新实例状态后重试，不当作 404 |

## 9. 结构化错误流程

- `workspace_invalid_path`：表单内提示并保持输入。
- `workspace_entry_not_found`：提示对象已变化，刷新父目录。
- `workspace_entry_exists`：保留名称/目标，允许用户修改。
- `workspace_directory_not_empty`：进入递归删除确认，不自动重试。
- `workspace_revision_conflict`：保留 draft，提供刷新或明确覆盖入口。
- `workspace_readonly`：显示 maintenance 受限 mutation 状态及当前仍允许的 list/read/delete 操作。
- `workspace_file_too_large` / `workspace_quota_exceeded`：显示限制和清理建议。
- Node unavailable：显示基础设施错误，不混淆为文件错误。

## 10. 可访问性

- 文件树支持键盘上下移动、展开、折叠和打开。
- 所有图标按钮有可读标签和 focus indicator。
- 行内输入支持初始焦点、Enter 提交和 Esc 取消；确认条、pending/disabled 状态和危险操作颜色符合 Dify 设计系统。
- readOnly 通过控件状态与可读说明共同表达；错误不只依赖颜色表达。
- 禁用搜索入口可获得键盘焦点并读出 tooltip/`aria-describedby`，不能形成无反馈的键盘陷阱。
