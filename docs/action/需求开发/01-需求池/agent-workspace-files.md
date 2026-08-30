# Agent Workspace 文件管理（列表 + 增删改查）

> 状态: 草稿 | 日期: 2026-08-30 | 用途: 需求入口

## 关联文档

- **母需求（8 项能力的第 1 项「文件编辑」）**: [agent-edit-publish-frontend](./agent-edit-publish-frontend.md)
- 后端地基决策（路线二文件驱动）: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- 姊妹需求（同 preview 面板界面）: [agent-preview-chatgpt-ui](./agent-preview-chatgpt-ui.md)
- PRD: [agent-workspace-files](../02-PRD/agent-workspace-files.md)
- 接口契约: [agent-workspace-files-api](../05-接口与数据契约/agent-workspace-files-api.md)
- TRD: [后端](../03-TRD/agent-workspace-files-backend.md) / [前端](../03-TRD/agent-workspace-files-frontend.md)

---

## 一句话需求

在 agent-v2 preview 面板提供 **workspace 工作目录的文件管理**：文件树列表 + 文件内容查看/编辑（Monaco）+ 新建/保存/删除。界面参考 assistant-ui demo 的「代码」Tab（左树右内容）形态，用 Dify 设计系统实现。

**优先级**：中（第二期可用性；母需求 [agent-edit-publish-frontend](./agent-edit-publish-frontend.md) 第 1 项，edit 态核心界面）。

---

## 背景

母需求 [agent-edit-publish-frontend](./agent-edit-publish-frontend.md) 的 8 项能力里，第 1 项「文件编辑」是 edit 态的核心新界面。它对应 assistant-ui demo 的「代码」Tab（文件树 + 代码查看器）。

> **重要澄清**：demo 的「代码」Tab **不是 assistant-ui 能力**——assistant-ui 是纯聊天 UI 库，不提供文件编辑器。demo 那个 Tab 是独立 demo 用 Tailwind 自拼的文件浏览器，编辑器需自接 Monaco。所以「接入 demo 方法」= **视觉/交互对齐**，不是复用组件。

## 现状：链路断裂（代码核实 2026-08-30）

审计发现这**不是在完好只读基础上加 CRUD，而是在断裂链路 + 残留契约上重建**：

| 操作 | 前端 | console 后端 | node 内部 surface | store 底层 |
|---|---|---|---|---|
| list 目录 | 有但**调用悬空** | **已删除** | 有（仅文件名） | 有 |
| read 内容 | 有但**调用悬空** | **已删除** | **缺失** | 有 |
| upload | 有（实为下载用） | **已删除** | 有 | 有(write) |
| delete | 缺失 | **已删除** | 有 | 有 |
| write/编辑 | 缺失 | 缺失 | 仅 store 有,未暴露 | 有 |
| rename/mkdir/move | 缺失 | 缺失 | 缺失 | 缺失 |

**三个关键事实**：
1. **console sandbox 路由已删**：`agent_app_sandbox.py` + service 在 commit `0166bb8`/`be56151` 被删（依赖同批删的旧 `dify_agent.client`）。前端 `sandbox.files.*` 调的接口后端已不存在，`types.gen` 里是**残留过时契约**。
2. **面板未启用**：`working-directory-panel.tsx`（684 行）当前没挂载（`composer-session.tsx:519-522` 传 `undefined`/`false`，且仅 `mode==='build'` 显示）——等于死代码，但可作为前端重建的起点参考。
3. **网关缺方法**：console→node 的 `node_agent_client.py` 只有 `upload`，无 `list_files`/`read_file`。
4. **地基安全模型在**：底层 `local_file_store` 有 `list/read/write/delete/touch`，路径 realpath containment 防逃逸（拒 `../`/绝对路径/symlink），租户走 owner chain。

## 已定决策（2026-08-30 用户确认）

1. **第一期 CRUD 范围** = **list + read + write（编辑保存）+ delete** 四项；rename/mkdir/move 留后续。
2. **编辑器** = 复用仓库已有 Monaco（`@monaco-editor/react` 在 catalog；现成封装 `web/app/components/workflow-shared/nodes/_base/components/editor/code-editor/`），不新引依赖。
3. **目录范围** = workspace 工作目录（agent 干活的文件），非 `.claude/` 配置目录。

## 范围边界

- **在范围**：贯通四项操作（list/read/write/delete）的完整链路：前端 UI（树 + Monaco）→ 重建 console 路由 → 给 node_agent_client 加方法 → node surface 补 read/write → 复用 store。
- **不在范围**：rename/mkdir/move（含 store 底层缺失，后续）；`.claude/` 配置目录编辑（虽同属母需求第 1 项，但 scope 不同，本期先 workspace）；富文件类型编辑（图片等只读预览）。
- **安全必守**：写/删是敏感操作，路径边界 + 租户 owner chain + maintenance 态禁写，全链路强制。

## 关键风险

- **残留契约陷阱**：`types.gen` 里的 `sandbox` 路由是删除前的残留，重建时要么复用命名（走新 console 路由 + 重新生成契约），要么另起路径。TRD 需定，避免打到已删的 404。
- **写操作安全**：这是全新的写入面，必须复用 store 的 containment + owner chain，且加 maintenance 禁写、path 校验的测试。

## 排序

在 [agent-preview-chatgpt-ui](./agent-preview-chatgpt-ui.md)（界面）与 [agent-session-history](./agent-session-history.md)（历史）之后，或独立并行——因它是全栈重建、爆炸半径大，建议独立推进。
