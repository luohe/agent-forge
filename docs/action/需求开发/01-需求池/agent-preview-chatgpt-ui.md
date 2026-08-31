# Agent Preview 会话界面精修

> 状态: 已完成 | 日期: 2026-08-31 | 用途: 需求入口

> **最终交付说明（2026-08-31）**：视觉方向经历一次改定。初版按 Claude 风（奶油底 `#F0ECE0` + 赭石 accent `#c96442` + 衬线）落地并通过验证；随后用户对照 assistant-ui demo 改定为 **黑白灰极简线框风 + 常驻左侧会话栏两栏布局**，作为最终交付形态。实际实现：
> - **两栏布局**：常驻左侧会话栏（显会话标题、按今天/昨天/更早分组、新建按钮、可折叠）+ 右侧聊天区（顶栏显 Agent 名）。取代原右上角 Popover 切会话。
> - **黑白灰配色**：中性面用 Dify 语义 token（`bg-background-default`/`bg-background-section`/`border-divider-*`/`text-text-*`，自带明暗适配），仅发送/停止圆钮保留 `--color-preview-accent`（light 黑 / dark 白）。去掉衬线，回落默认 sans。
> - **抖动修复**：ActionBar 去 `autohide="not-last"`，复制按钮常驻挂载仅 opacity 显隐，hover 不再撑高。
> - 工具卡片三态、Dify Markdown 代码块、复制、滚到底部保留。
> 详见[前端 TRD](../03-TRD/agent-preview-chatgpt-ui-frontend.md)。文件名仍沿用 `agent-preview-chatgpt-ui` 前缀（不改名以免断链）。

## 关联文档

- **上游实现选型（本需求是其 Phase 1 视觉部分的深化）**: [agent-chat-assistant-ui](./agent-chat-assistant-ui.md)
- **姊妹需求（数据层，配套一起做）**: [agent-session-history](./agent-session-history.md)
- PRD: [agent-preview-chatgpt-ui](../02-PRD/agent-preview-chatgpt-ui.md)
- TRD（前端）: [agent-preview-chatgpt-ui-frontend](../03-TRD/agent-preview-chatgpt-ui-frontend.md)
- **参考蓝本**: assistant-ui 官方 Claude 示例 `apps/docs/components/pages/examples/claude.tsx`（源码位于 `/Users/xiazhiqiang14/o2o/assistant-ui`，v0.15.17）；`web/xulux-chatgpt-demo/`（ChatGPT 版）为同结构对照参考

> **需求简称说明**：文件名沿用 `agent-preview-chatgpt-ui`（已建立的跨目录前缀，不改名以免断链），但**视觉目标是 Claude 风格**（2026-08-30 用户改定，参考蓝本从 chatgpt.tsx 换成 claude.tsx）。二者结构同源（同一套 assistant-ui primitive），差异仅在配色/字体规范。

---

## 一句话需求

把 agent-v2 preview 会话界面，参考 assistant-ui 官方 **Claude 示例**（`claude.tsx`）的布局与交互，**全量对齐**——用 Dify 设计系统（Tailwind token + iconify + dify-ui primitive）重新实现，不搬 demo 的硬编码色值与 lucide 图标。

**优先级**：中（第二期可用性；排在 [agent-session-history](./agent-session-history.md) 数据层之前先做，见排序）。

---

## 背景

[agent-chat-assistant-ui](./agent-chat-assistant-ui.md) 已定路线②「完全接入」并落地 Phase 1 的骨架：preview 渲染层已 100% 换成 assistant-ui primitive（`preview-thread.tsx`），底层保留自研 SSE 状态栈。但当前 `preview-thread.tsx` 是**最小实现**——纯文本渲染、无空状态、无消息操作、简单左右气泡。

assistant-ui 官方 `claude.tsx` 示例是一份完整的 Claude 风格参考实现（基于 assistant-ui v0.15.17），布局与交互丰富度远高于当前 preview。本需求把该示例的形态**全量对齐**到 preview 面板。

## Claude 风格视觉特征（对齐目标）

- **配色**：奶油底色（demo `#F0ECE0`）、侧栏更深奶油（`#EAE4D3`）、白色 composer、赭橙 accent（`#c96442`，用于发送按钮/Sparkle 图标/选中勾选）、用户气泡浅褐（`#E5E0D6`）。
- **字体**：衬线 `font-serif`（标题、正文、模型名、动作标签均衬线）。
- **空状态**：Sparkle✦ 图标 + "How can I help you today?" 衬线大标题 + 居中 composer + 模式标签（Write/Learn/Code/From Drive/From Calendar）。
- **模型选择器**：composer 内嵌下拉（Sonnet/Opus/Haiku + 描述）。
- **消息布局**：居中 `max-w-3xl`；用户浅褐气泡靠右；助手 `prose` 平铺、衬线。
- **动作条**：用户消息 Edit+Copy；助手消息 Copy+点赞+点踩+Reload。

> 以上色值/字体是 demo 的硬编码值，**对齐时全部翻译成 Dify 设计系统 token**（见 PRD/TRD），不照搬。

## 现状差距（demo 有、当前 preview 缺）

| 能力 | Claude demo | 当前 preview |
|---|---|---|
| Markdown 渲染（代码高亮/列表/表格） | ✅ | ❌ 纯文本 |
| 空状态引导（Sparkle + 衬线标题 + 居中 composer + 模式标签） | ✅ | ❌ 无 |
| 消息操作栏（复制/重生成/点赞/编辑） | ✅ ActionBar | ❌ 无 |
| Claude 气泡布局（居中 max-w-3xl、衬线正文） | ✅ | ⚠️ 简单左右对齐、无衬线 |
| Claude 配色（奶油底 + 赭橙 accent） | ✅ | ⚠️ 通用 Dify 面板色 |
| composer 内嵌模型选择器 | ✅ | ❌ 无 |
| 附件预览（图片/文件卡片） | ✅ | ❌（属上游 Phase 2） |
| 完整 Composer（附件/语音/听写） | ✅ | ⚠️ 仅发送/停止 |
| 工具卡片三态（running/done/error） | ❌ demo 无工具渲染 | ✅ 当前已有，保留 |

## 范围边界

- **在范围**：agent-v2 preview 会话路的渲染层（`preview-thread.tsx` 及配套），视觉与交互全量对齐 demo。
- **不在范围、不碰**：build 旧路、共享 `@/app/components/base/chat`（73 消费者）——延续上游需求的铁律。
- **用 Dify 设计系统重实现**：不引 lucide-react（用 `i-ri-*`）、不用 demo 硬编码色值（用 `bg-components-*` token）、Markdown 复用已有 `app/components/base/markdown` 栈，不引 `@assistant-ui/react-markdown`。
- **数据层缺口不在本需求**：历史工具回显、按回合聚合归 [agent-session-history](./agent-session-history.md)。本需求只管渲染层形态。

## 关键前提（实现前已由只读调查证实，2026-08-30）

- **几乎零新依赖**：demo 唯一功能性依赖是 Markdown 渲染，Dify 仓库已有等价栈（`base/markdown` + shiki 高亮），直接复用。其余 demo 元件均为纯样式/布局，用 Dify token 重写。
- **runtime 兼容**：demo 用 AI SDK runtime，我方用 `useExternalStoreRuntime`，二者产出同一 `AssistantRuntime`，primitive 通用，布局对齐不受 runtime 差异影响。
- **主要成本点**：ActionBar（重生成/编辑/分支/反馈）在 external-store 下需 store 提供回调（`onReload`/`onEdit`/`setMessages`/feedback），其中重生成/分支依赖后端能力——单向 SSE 下这些可能超出本期，见 PRD 边界。

## 排序

先做本界面需求（纯前端渲染层），再做 [agent-session-history](./agent-session-history.md)（前后端数据层）。原因：界面对齐不依赖后端改动，可独立交付；历史回显需要后端投影改造，周期更长。用户已确认此顺序（2026-08-30）。
