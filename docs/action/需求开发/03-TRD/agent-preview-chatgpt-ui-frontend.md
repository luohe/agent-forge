# Agent Preview 会话界面全量对齐 Claude 风格 — 前端 TRD

> 状态: 已完成 | 日期: 2026-08-30

> **命名说明**：文件名沿用 `agent-preview-chatgpt-ui` 前缀（跨目录已建立，不改名以免断链），**视觉目标为 Claude 风格**（2026-08-30 用户改定）。

## 关联文档

- PRD: [agent-preview-chatgpt-ui](../02-PRD/agent-preview-chatgpt-ui.md)
- 需求来源: [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md)
- 上游实现选型（骨架已落地）: [agent-chat-assistant-ui](../01-需求池/agent-chat-assistant-ui.md) + [TRD](./agent-chat-assistant-ui.md)
- 姊妹需求（数据层）: [agent-session-history](../01-需求池/agent-session-history.md)
- 参考蓝本: assistant-ui 官方 Claude 示例 `claude.tsx`（**不在本仓库**；官方规格见 assistant-ui.com/examples/claude）。仓库内 `web/xulux-chatgpt-demo/components/examples/chatgpt.tsx` 是同结构 ChatGPT 对照，仅供 primitive 接法参考。

---

## 概述

本文档覆盖 agent-v2 preview 会话**前端渲染层**的视觉与交互全量对齐。基于上游已落地的 `useExternalStoreRuntime` 骨架，把 `preview-thread.tsx` 从最小实现扩成 Claude 风格完整体验。**纯前端**，不涉及后端改动（后端数据层归 [agent-session-history](../01-需求池/agent-session-history.md)）。

**核心策略**：借鉴 demo 的布局/交互结构，用 Dify 设计系统重写；不搬 demo 硬编码色值与 lucide 图标；Markdown 复用 Dify 已有 `base/markdown` 栈。

> **实现完成（2026-08-30，初版 Claude 风）**：`preview-thread.tsx` 已接 Dify `<Markdown>`（`useMessagePartText` 取文本）、复制 ActionBar、ScrollToBottom、Claude 布局（居中列/浅褐用户气泡/衬线正文）；Sparkle 空状态落在容器 `agent-preview-session-chat.tsx` 的 `EmptyState`（保留 Agent 身份 + `i-ri-sparkling-fill` + `empty.prompt` 文案）。配色采策略 B：`--color-preview-*` 定义在 `themes/manual-{light,dark}.css`，preview 内用 `bg-[var(--color-preview-*)]`。i18n 新增 `actions.copy`/`actions.scrollToBottom`/`empty.prompt`，同步 23 个 locale。测试：preview-thread.spec + 容器 spec 扩测，preview 目录 140 用例全绿。

> **v2 改版完成（2026-08-31，最终交付：黑白灰两栏）**：用户对照 demo 改定方向，在初版基础上：
> - **两栏化**：容器 `agent-preview-session-chat.tsx` ready 分支从单栏改为常驻左侧会话栏 + 右侧聊天区。删掉右上角 session Popover；左栏渲染增强版 `session-list.tsx`（显 `title`、按 `updated_at` 分组今天/昨天/更早、新建会话按钮、`w-56`↔`w-12` 折叠、当前高亮）；右侧加顶栏显 Agent 名。`SessionSummary` 加 `title?`/`updated_at?`。
> - **黑白灰配色**：`preview-thread.tsx` 13 处 `var(--color-preview-*)` 中性引用改为 Dify 语义 token（`bg-background-default`/`bg-background-section`/`border-divider-*`/`text-text-*`/`state-destructive-*`）；`themes/manual-{light,dark}.css` 删 canvas/fg/muted/surface/border/user-bubble 六个变量，仅留 `--color-preview-accent`（light `#0d0d0d`/dark `#ffffff`）+ `--color-preview-accent-fg` 给发送/停止圆钮。全部 `font-serif` 去除，回落默认 sans。
> - **抖动修复**：ActionBar 去 `autohide="not-last"`，常驻挂载仅 opacity 显隐。
> - i18n 再增 5 key（`sessionList.group.{today,yesterday,earlier}`、`sessionList.{expand,collapse}`），同步 23 locale。测试：新增 `session-list.spec.tsx`、抖动回归、容器两栏用例；preview 目录 146 用例全绿；tsc/lint 通过。

## 现状事实基线（代码查实 2026-08-30，初版基线；v2 改版见上方 v2 说明）

- **runtime 挂载**：[agent-preview-session-chat.tsx:160](../../../web/features/agent-v2/agent-detail/configure/components/preview/agent-preview-session-chat.tsx) `useExternalStoreRuntime({messages, isRunning, onNew, onCancel, convertMessage})` + `AssistantRuntimeProvider` + `<PreviewThread>`。
- **容器已有成熟实现（必须保留融合，不被 demo 覆盖）**：三态通知 degraded/initializing（:178-195）、session 列表 Popover（:204-223）、`EmptyState` 带 Agent 图标（:35-67）、i18n key（`agentV2` 命名空间）、`controllerRef` 契约 send/stop/restart（:168-176）。
- **PreviewThread 现状**：[preview-thread.tsx](../../../web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx) primitive 自拼；`TextPart` 是纯文本 `MessagePartPrimitive.Text`（**无 markdown**）；已有 `ToolCallPart` 三态卡片（running/done/error，比 demo 完善，**保留**）；Composer 仅 send/stop。
- **可复用 markdown 栈**：`import { Markdown } from '@/app/components/base/markdown'`，接口 `<Markdown content={string} isAnimating? />`，内建 shiki 高亮 + LaTeX + think tag + streamdown 流式。**直接复用，不引 `@assistant-ui/react-markdown`**。

## 核心设计

### Claude 配色落地策略（关键决策）

Claude demo 的奶油底（`#F0ECE0`）、赭橙 accent（`#c96442`）、浅褐气泡（`#E5E0D6`）、衬线字体在 Dify token 体系里**无直接对应**（Dify 是中性灰蓝面板）。落地有三种取向，本 TRD 建议 **B**：

- **A. 就近映射现有 Dify token**：视觉会偏离 Claude 风格（拿不到奶油/赭橙），不满足「对齐 Claude」目标。
- **B（建议）. 新增 preview 专属 CSS 变量**：在 preview 作用域内定义一组 Claude 调色 token（`--preview-canvas`/`--preview-accent`/`--preview-user-bubble` 等），映射 demo 色值 + 暗色对应值，仅作用于 preview 容器，不污染全局 Dify token。图标仍用 `i-ri-*`，字体用 `font-serif`（或 Dify 已有 serif 栈）。
- **C. 直接硬编码**：违反 `web/CLAUDE.md`（禁裸色值），不采。

> 采 B 时，token 定义位置与命名需与 Dify 主题机制兼容（暗色走 `:root`/`.dark` 或 data-theme），实现前查 `web/` 现有主题 token 定义方式。此为本需求最大的样式工程点。

### 布局对齐（Claude demo → Dify token / preview 专属 token）

`claude.tsx` 结构映射到 PreviewThread，硬编码色值按上述策略 B 处理：

| demo 元素 | demo 样式 | 对齐后 |
|---|---|---|
| Thread 容器 | `bg-[#F0ECE0] font-serif text-[#1a1a18]` | `bg-[var(--preview-canvas)] font-serif text-[var(--preview-fg)]` |
| 消息列居中 | `mx-auto w-full max-w-3xl` | 同（纯布局，直接用） |
| 用户气泡 | `bg-[#E5E0D6] rounded-2xl` | `bg-[var(--preview-user-bubble)] rounded-2xl`（或延续现状 `bg-components-chat-bubble-user-bg`） |
| 助手消息 | `prose font-serif` 平铺 | 平铺 + `font-serif`（`space-y-2` 承载 markdown + 工具卡片） |
| Composer | 白底 `rounded-2xl border-[#E5E0D6]` | `rounded-2xl bg-components-panel-bg border-[var(--preview-border)]` |
| accent（发送/Sparkle/勾选） | `bg-[#c96442]` | `bg-[var(--preview-accent)] text-white` |
| 图标 | lucide `ArrowUpIcon`/`Sparkle`/`ChevronDownIcon` 等 | `i-ri-*`（`i-ri-arrow-up-line`/`i-ri-sparkling-fill`/`i-ri-arrow-down-s-line` 等） |

### F-1 Markdown 渲染

`preview-thread.tsx` 的 `TextPart` 改为读取当前 part 文本 → `<Markdown content={text} />`。assistant-ui 的 `MessagePartPrimitive` 提供文本；用 `MessagePartPrimitive.Text` 的 `smooth` 或从 part state 取 text 传入 `<Markdown>`。流式态可透传 `isAnimating={isRunning}`。助手消息外层套 `font-serif` 承接 Claude 正文风格。工具卡片 `ToolCallPart` 的 result 展示也可选用 `<Markdown>`（string result），或保留 `<pre>`。

### F-2 空状态融合（Claude 式）

demo 空状态 = Sparkle✦ + 衬线大标题 + 居中 composer + 模式标签。当前 `EmptyState`（Agent 图标 + 名称 + 描述）已有 Agent 身份信息。融合策略：**保留 Agent 图标身份**，采用 demo 的**居中布局 + Sparkle 强调 + 居中 composer**——空会话时 composer 居中于引导区下方，有消息后 composer 回到底部。模式标签（Write/Learn/Code…）默认省略（PRD §3.3）。用 `ThreadPrimitive.Empty` / `ThreadPrimitive.If empty` 切换。

### F-4 消息复制 + F-9 导出

用 assistant-ui `ActionBarPrimitive.Root` + `ActionBarPrimitive.Copy`（纯前端开箱可用）；hover 显示（`opacity-0 group-hover/message:opacity-100`），`i-ri-file-copy-line` / 已复制 `i-ri-check-line`。用户消息也带 Copy（+ Edit 默认不接）。导出用 `ActionBarPrimitive.ExportMarkdown`（P1）。**不接** Reload/Edit/Feedback（PRD §3.3，external-store 单向 SSE 下需后端能力）。

### F-5 ScrollToBottom

`ThreadPrimitive.ScrollToBottom` primitive + 悬浮圆钮 `i-ri-arrow-down-line`，Claude 底色 + border。

### F-6 Composer 对齐（Claude 式）

沿用现有 send/stop 语义（`ThreadPrimitive.If running` 切换 `ComposerPrimitive.Send` / `ComposerPrimitive.Cancel`，**不 abort SSE**）。发送/停止按钮用赭橙 accent。多行 `ComposerPrimitive.Input`。模型选择器（F-10）用 dify-ui 的 dropdown primitive 内嵌 composer 底栏，默认仅展示当前模型（PRD 开放问题 2）。加号/语音/听写属 PRD §3.3，本期不做或仅占位。

### F-10 模型选择器（展示态，P1）

composer 底栏内嵌下拉，展示 Agent 当前配置的模型名（衬线）。默认**只读展示**，不可切（切换语义待定，PRD 开放问题 2）。用 dify-ui dropdown，不引 demo 的 `@/components/ui/dropdown-menu`。

### 工具卡片（F-8）

保留现有 `ToolCallPart`（running/done/error 三态），并入新的助手消息 `MessagePrimitive.Parts` 的 `tools.Fallback`（现状已是此接法）。demo 本身无工具渲染，这是我方增量，卡片配色并入 Claude 调色。

## 修改清单

| 文件 | 变更 | 原因 |
|------|------|------|
| `preview/preview-thread.tsx` | 扩写：Claude 布局（居中列/浅褐气泡/衬线）；`TextPart` 接 `<Markdown>`；加 ActionBar（复制/导出）；加 ScrollToBottom；空状态 Sparkle + 居中 composer；模型选择器展示态 | F-1~F-6、F-9、F-10 主体 |
| `preview/agent-preview-session-chat.tsx` | 微调：空状态布局融合（EmptyState + Sparkle）；其余容器逻辑（三态/session Popover/controllerRef）保留 | F-2、保留现有能力 |
| preview 作用域样式（新增 CSS 变量，位置待定：`preview-thread.tsx` 顶层容器 class 或就近 css） | 新增：Claude 调色 token（canvas/accent/user-bubble/border + 暗色） | F-7 配色策略 B |
| `web/i18n/en-US/agent-v2.*` + 各 locale | 新增：空状态标题、复制/导出 aria-label 等 key | i18n 约束 |
| `preview/__tests__/preview-thread.spec.tsx` | 扩：markdown 渲染挂载、复制反馈、空状态切换、工具卡片并入断言 | 验收 |

> **无新依赖**（Markdown 复用 `base/markdown`；模型下拉用 dify-ui；不引 demo 的 lucide/`@/components/ui/*`）。

## 配置变更

无环境变量/配置项变更。i18n key 新增需同步 `web/i18n/en-US/` 与所有支持 locale（`web/CLAUDE.md` 约束）。

## 验证方式

1. **Vitest/RTL**：`preview-thread.spec.tsx` 扩测（markdown 挂载、复制态、空状态切换、工具卡片保留）；沿用 `web/docs/test.md`，用 `frontend-testing` skill。
2. **真实浏览器**：起 dev（`dev/start-*`），在 preview 发含代码块/列表的消息，核对 markdown 高亮、空状态引导、复制、滚到底、深浅色主题。
3. `tsc --noEmit` 零错误。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| **Claude 配色（奶油/赭橙）在 Dify token 无对应** | 要么偏离 Claude 风格,要么破坏 Dify 主题一致性 | **本需求最大工程点**：采策略 B（preview 作用域专属 CSS 变量），映射 demo 色值 + 暗色,不污染全局；实现前查 Dify 主题 token 机制 |
| 衬线 `font-serif` 与 Dify 字体栈冲突 | 正文风格不统一 | 用 Dify 已有 serif 栈或 preview 作用域字体变量;确认 markdown 渲染在 serif 下可读 |
| `base/markdown` 是 `dynamic(ssr:false)` + streamdown，流式高频 re-render 性能 | 长答复卡顿 | 复用现有栈（build 路已在用，性能已验）；`isAnimating` 交给库内节流 |
| ActionBar 的 Copy 在 external-store 下依赖 message state | 复制无效 | Copy 是纯前端读当前 message text，不需后端；已由 demo 验证可用 |
| 空状态 composer 居中/底部切换布局抖动 | 视觉跳变 | 用 `ThreadPrimitive.If empty` 条件渲染，避免双 composer 并存 |
| 过度对齐 demo 引入 preview 语境不适用的按钮 | 交互误导（重生成污染 transcript 等） | 严守 PRD §3.3 边界，默认只做复制/导出;模型选择器/模式标签默认只读或省略 |

## 待核实项（实现前回查）

- **Dify 主题 token 定义机制**（策略 B 落地前提）：preview 作用域新增 CSS 变量的位置与暗色切换方式（`:root`/`.dark`/data-theme）——实现前查 `web/` 现有 token 定义。
- `i-ri-sparkling-fill`（或等价）是否在 iconify 集合里可用（空状态 Sparkle）。
- `MessagePartPrimitive.Text` 取当前 part 纯文本传给 `<Markdown>` 的确切接法（是否需从 part state 读，还是用 `components={{Text}}` 拿 text prop）——实现前查 assistant-ui v0.15.17 `MessagePart` 组件契约。
- `ActionBarPrimitive.ExportMarkdown` 在 external-store runtime 下是否需额外 store 支持（vs Copy 的纯前端）。
- 模型选择器（F-10）取 Agent 当前配置模型的数据来源（preview 已知 agentId,模型在 configure 状态里）。
- 空状态「居中 composer」与现有 `emptyState` prop 传入方式的融合点（当前 EmptyState 由父组件传入 PreviewThread）。
- 文档不等同代码事实：实现前回查 `preview-thread.tsx`、`base/markdown` 当前接口。
