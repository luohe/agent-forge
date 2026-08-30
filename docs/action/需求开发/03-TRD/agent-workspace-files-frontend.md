# Agent Workspace 文件 CRUD — 前端 TRD

> 状态: 草稿 | 日期: 2026-08-30

## 关联文档

- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- 后端 TRD: [agent-workspace-files-backend](./agent-workspace-files-backend.md)
- 界面姊妹需求（Claude 风格）: [agent-preview-chatgpt-ui-frontend](./agent-preview-chatgpt-ui-frontend.md)

## 概述

在 preview 面板提供 workspace 文件管理 UI：左文件树 + 右 Monaco 编辑器 + 新建/保存/删除。**起点是现有但未启用的** `working-directory-panel.tsx`（684 行只读浏览器）——它调的 console 路由已删，需切到新 `workspace/files` 契约，并从只读扩成 CRUD。Monaco 复用仓库现成封装，不新引依赖。

## 现状事实基线（代码查实 2026-08-30）

- **`working-directory-panel.tsx`（684 行，未启用）**：已有文件树（`buildSandboxFileTree` :88）、面包屑（`working-directory-breadcrumb.tsx`）、懒加载子目录（`useQueries` :348）、只读预览（文本/图片）。但：
  - 调的 `sandbox.files.*`（:285/:302/:397）**是已删除路由的残留契约** → 必须切到新 `workspace/files`。
  - **无写/删/新建**、无 Monaco（内容走 `AgentSkillDetailDialog` 只读预览 :626）。
  - **未挂载**：`composer-session.tsx:519-522` 传 `undefined`/`false`，仅 `mode==='build'` 显示。
- **Monaco 现成封装**（复用，不新引）：`web/app/components/workflow-shared/nodes/_base/components/editor/code-editor/index.tsx`（`@monaco-editor/react` 在 catalog）。
- **数据访问**：走 `@/service/client` 的 `consoleClient`/`consoleQuery`（generated），新 `workspace/files` 契约 regen 后可用。

## 核心设计

### 组件结构

```
WorkspaceFilesPanel（改造自 working-directory-panel.tsx）
├─ 左：FileTree（复用现有树 + 面包屑；切新契约；加右键/按钮菜单：新建/删除）
├─ 右：FileViewer
│   ├─ 文本 → CodeEditor（复用 Monaco 封装，按扩展名设语言）
│   └─ 图片/二进制 → 只读预览（现有）
└─ 工具栏：新建文件、保存（有改动时激活）、删除
```

### 数据流（切新契约）

| 操作 | 前端调用（generated client） | 契约端点 |
|---|---|---|
| list | `consoleQuery` GET workspace/files?path | `GET .../preview/workspace/files` |
| read | `consoleQuery` GET workspace/files/read?path | `GET .../files/read` |
| write | `consoleClient` PUT workspace/files | `PUT .../files` |
| delete | `consoleClient` DELETE workspace/files?path | `DELETE .../files` |

### F-1 文件树（复用 + 切契约）

复用 `buildSandboxFileTree` + 懒加载 + 面包屑，把数据源从残留 `sandbox.files.get` 切到新 `workspace/files`。`WorkspaceFileEntry` 的 type/size/mtime 渲染图标（复用 `getFileIconType`）。

### F-2 读 + F-3 编辑保存（Monaco）

- 点击文件 → `read` → 文本进 `CodeEditor`（Monaco），按扩展名设 language；二进制/图片走只读预览。
- Monaco 可编辑；本地维护 dirty 状态（当前内容 ≠ 已保存内容）。
- 保存 → `write`（PUT）→ 成功清 dirty + toast；失败（如 maintenance 409）toast 明确提示。
- 切换文件/关闭有未保存改动 → 确认提示（防丢失）。

### F-4 新建 + F-5 删除

- 新建：工具栏按钮 → 输入文件名（+ 所在目录）→ `write` 空内容或初始内容 → 刷新树。
- 删除：文件项菜单/按钮 → **确认弹窗**（`Dialog`，防误删）→ `delete` → 从树移除 + toast。

### 挂载启用

现 `working-directory-panel` 未启用。本需求需：
- 决定入口形态（PRD 开放问题 1）：preview 独立 Tab / 侧边抽屉 / 复用现有 `use-working-directory-panel` 抽屉钩子。
- 若复用抽屉钩子：`composer-session.tsx` 传入真实 `onOpenWorkingDirectory` + `showWorkingDirectoryAction`，去掉 `mode==='build'` 限制（或按 edit 态显示）。

### 视觉

文件树/工具栏用 Dify token + `i-ri-*`；若与 [agent-preview-chatgpt-ui](./agent-preview-chatgpt-ui-frontend.md) 的 Claude 风格并存，配色协调（代码模块可不强套 Claude 奶油色，用中性 Dify 面板色即可，因它是工具性面板非对话区）。

## 修改清单

| 文件 | 变更 | 原因 |
|------|------|------|
| `preview/working-directory-panel.tsx` → 改造/重命名 `workspace-files-panel.tsx` | 切新契约；加 Monaco 编辑；加新建/保存/删除 + 确认弹窗；dirty 提示 | F-1~F-5 主体 |
| `preview/working-directory-breadcrumb.tsx` | 复用（可能微调数据源类型） | 导航 |
| `preview/hook/use-working-directory-panel.tsx` | 启用挂载；接入口 | 面板启用 |
| `composer-session.tsx`（:519-522） | 传真实 handler，启用入口（edit 态） | 挂载 |
| Monaco 封装 | 复用 `workflow-shared/.../code-editor`，不改 | 编辑器 |
| `types.gen`（regen 后） | 用新 `Workspace*` 类型，删残留 `Sandbox*` 引用 | 契约对齐 |
| `__tests__/workspace-files-panel.spec.tsx`（新） | 树渲染、Monaco 挂载、保存/删除交互、dirty 提示、越界错误提示 | 验收 |

> **无新依赖**（Monaco 已在 catalog；client 用 generated）。

## 验证方式

1. **Vitest/RTL**：树渲染（mock list）、点击读文件挂 Monaco、编辑触发 dirty、保存调 write、删除确认弹窗、maintenance 错误提示。沿用 `web/docs/test.md` + `frontend-testing` skill。
2. **真实浏览器**：起服务，preview 打开文件面板 → 浏览树 → 开文件（高亮）→ 编辑保存 → 新建 → 删除；验证越界路径/维护态被拒且有提示。
3. `tsc --noEmit` 零错误。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| 残留 sandbox 契约与新 workspace 契约混淆 | 调到已删 404 | regen 后全量切新契约；grep 清 `sandbox.files` 旧调用 |
| Monaco 首次加载重（bundle） | 面板打开卡顿 | 复用现有封装（已 dynamic import）；按需加载 |
| dirty 状态 + 文件切换丢改动 | 用户丢失编辑 | 切换/关闭前确认弹窗；保存前不切 |
| 编辑期 Agent 也写同文件 | 覆盖冲突 | PRD 开放问题 4：默认后写覆盖；如需检测留后续 |
| 大文件进 Monaco 卡死 | 浏览器卡 | 后端 truncated + 前端对超大文件只读/提示 |
| 工具性面板套 Claude 奶油色突兀 | 视觉不协调 | 代码面板用中性 Dify 面板色，不强套对话区风格 |

## 待核实项（实现前回查）

- 入口形态最终决定（PRD 开放问题 1）：Tab / 抽屉 / 复用现有钩子。
- Monaco 封装 `code-editor/index.tsx` 的 props 接口（language/value/onChange/readOnly），确认可直接用。
- `working-directory-panel` 改造 vs 新建组件的取舍（684 行，多数只读逻辑可复用，建议原地改造 + 重命名）。
- 契约 regen 后 `consoleQuery`/`consoleClient` 的 workspace/files 方法名。
- 文档不等同代码事实：实现前回查 `working-directory-panel.tsx`、Monaco 封装、`composer-session.tsx` 当前实现。
