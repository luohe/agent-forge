# Agent Preview 会话界面精修 — PRD

> 状态: 已完成 | 日期: 2026-08-31

> **最终交付说明（2026-08-31）**：本 PRD 正文记录的是初版 Claude 风格目标（已落地验证）。最终交付经用户改定为**黑白灰极简线框风 + 常驻左侧会话栏两栏布局**——去掉奶油/赭石/衬线，中性面切 Dify 语义 token，仅发送圆钮保留黑白 accent；右上角 Popover 切会话改为常驻左栏（标题/时间分组/新建/折叠）；修复复制按钮 hover 抖动。交付形态与验收以[需求池最终交付说明](../01-需求池/agent-preview-chatgpt-ui.md)与[前端 TRD](../03-TRD/agent-preview-chatgpt-ui-frontend.md)为准。

## 关联文档

- 需求来源: [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md)
- 上游实现选型: [agent-chat-assistant-ui](../01-需求池/agent-chat-assistant-ui.md)
- 姊妹需求（数据层）: [agent-session-history](../01-需求池/agent-session-history.md)
- TRD（前端）: [agent-preview-chatgpt-ui-frontend](../03-TRD/agent-preview-chatgpt-ui-frontend.md)
- 参考蓝本: assistant-ui 官方 Claude 示例 `apps/docs/components/pages/examples/claude.tsx`（源码 `/Users/xiazhiqiang14/o2o/assistant-ui`，v0.15.17）

> **命名说明**：文件名沿用 `agent-preview-chatgpt-ui`（跨目录前缀已建立，不改名以免断链），**视觉目标为 Claude 风格**（2026-08-30 用户改定）。

---

## 1. 目标与背景

agent-v2 preview 面板是编辑者「像用户一样测试」Agent 的地方。当前渲染层（`preview-thread.tsx`）虽已换成 assistant-ui primitive，但只是最小实现：纯文本、无空状态、无消息操作、简单气泡。

本需求以 assistant-ui 官方 **Claude 示例**（`claude.tsx`）为蓝本，把 preview 会话界面**全量对齐**成 Claude 风格的完整体验，用 Dify 设计系统实现。

**成功标准（一句话）**：编辑者在 preview 里获得 Claude 风格的阅读与交互体验——奶油底色 + 赭橙 accent + 衬线正文、Sparkle 空状态引导、富文本答复、清晰的消息布局、常用消息操作、顺畅的输入区，且与 Dify 设计系统一致（token 化，不照搬 demo 硬编码色值）。

### Claude 风格视觉规范（对齐目标，demo 硬编码值 → 待 TRD 映射为 Dify token）

| 元素 | demo 值 | 说明 |
|---|---|---|
| 会话底色 | `#F0ECE0`（奶油） | 暖色背景，区别于通用 Dify 面板灰 |
| 侧栏底色 | `#EAE4D3`（深奶油） | — |
| accent | `#c96442`（赭橙） | 发送按钮、Sparkle 图标、选中勾选 |
| 用户气泡 | `#E5E0D6`（浅褐） | 靠右圆角 |
| 正文字体 | `font-serif`（衬线） | 标题/正文/模型名/动作标签 |
| composer | 白底圆角 `rounded-2xl` | 内嵌模型选择器 + 附件/语音 |

## 2. 用户故事

- **US-1**：作为编辑者，我希望 Agent 的答复能正确渲染 Markdown（代码块带高亮、列表、表格、行内代码），这样我能像真实用户一样读懂结构化输出。
- **US-2**：作为编辑者，我希望空会话有明确的引导（居中标题 + 输入框），这样我知道从哪里开始。
- **US-3**：作为编辑者，我希望每条答复下有常用操作（至少复制），这样我能快速取用 Agent 的输出。
- **US-4**：作为编辑者，我希望消息布局是 ChatGPT 式的居中列、用户消息靠右气泡、助手消息平铺，这样长对话读起来清爽。
- **US-5**：作为编辑者，我希望消息很多时有「滚到底部」按钮，这样我能快速回到最新答复。
- **US-6**：作为编辑者，我希望输入区支持多行、发送/停止状态清晰，这样输入体验顺畅。

## 3. 功能范围与验收标准

### 3.1 P0 — 必做（纯前端可落地，不依赖后端新能力）

| 编号 | 功能 | 验收标准 |
|---|---|---|
| F-1 | Markdown 渲染 | 助手文本 part 经 Dify `base/markdown` 栈渲染；代码块有高亮、支持列表/表格/行内代码；复用现有栈不新引 `@assistant-ui/react-markdown` |
| F-2 | 空状态引导（Claude 式） | 会话为空时显示 Sparkle✦ 图标 + 衬线大标题 + 居中 composer；有消息后切换为正常列表 + 底部 composer。标题文案走 i18n |
| F-3 | Claude 气泡布局 | 消息区居中 `max-w-3xl` 列；用户消息靠右浅褐圆角气泡；助手消息平铺、衬线正文（`prose`）；深浅色都正确 |
| F-4 | 消息复制 | 每条消息 hover 出现复制按钮；点击复制纯文本；有已复制反馈态（勾选） |
| F-5 | ScrollToBottom | 未在底部时显示悬浮「滚到底部」按钮，点击平滑滚到底；在底部时隐藏 |
| F-6 | Composer 对齐（Claude 式） | 白底圆角多行自适应输入；运行中显示停止按钮（赭橙）、空闲显示发送按钮（赭橙）；发送禁用态正确（延续现状 send/stop 语义，不 abort SSE） |
| F-7 | Claude 配色 → Dify token | demo 硬编码色值（奶油底/赭橙 accent/浅褐气泡/衬线）全部映射为 Dify token 或就近自定义 token；用 `i-ri-*` 图标；保留可见 focus indicator；无 lucide、无裸硬编码色值 |
| F-8 | 工具卡片保留 | 当前 running/done/error 三态工具卡片保留（demo 无工具渲染，这是我方增量），并入新布局 |

### 3.2 P1 — 可选（本期视排期，纯前端）

| 编号 | 功能 | 验收标准 |
|---|---|---|
| F-9 | 导出 Markdown | 助手消息可导出为 Markdown（assistant-ui `ExportMarkdown` 纯前端） |
| F-10 | 模型选择器（展示态） | composer 内嵌 Claude 风格模型下拉（Sonnet/Opus/Haiku + 描述）。**注意**：preview 的模型由 Agent 配置决定，此处若接需与配置联动，否则仅展示当前模型——落地方式见 §3.3/开放问题 |

### 3.3 待确认边界 — demo 有但 preview 语境下落地性存疑

以下是 Claude demo 里的能力，但在「单向 SSE + preview 测试会话」语境下需要产品决策，**默认不做**，除非确认：

| 功能 | 为何存疑 |
|---|---|
| 重新生成（Reload） | external-store 单向 SSE 下需后端重新发起 run；会污染 SDK transcript；preview 是测试非真实对话 |
| 编辑消息（Edit） | 同上，需后端 rerun；且 preview 消息编辑语义不清 |
| 点赞/点踩（Feedback） | preview 测试会话无反馈存储去处 |
| 模型选择器可切换 | preview 用 Agent 配置的模型；composer 内切模型是否覆盖配置、是否回写，语义待定（默认仅展示当前模型，不可切） |
| 模式标签（Write/Learn/Code…） | demo 里是装饰性 tab（`aria-hidden`/`tabIndex=-1`）；preview 无对应能力，默认不做或仅装饰 |
| 语音/听写（Dictate） | 需接语音能力，超出范围 |

> 这些若要做，属于独立的后端/能力需求，不在本前端渲染需求内。

## 4. 非目标

- 不动 build 旧路、不碰 `@/app/components/base/chat`（延续上游铁律）。
- 不做历史工具回显、按回合聚合（归 [agent-session-history](../01-需求池/agent-session-history.md)）。
- 不做附件（归上游 [agent-chat-assistant-ui](../01-需求池/agent-chat-assistant-ui.md) Phase 2）。
- 不引入 assistant-ui 的 markdown/lexical 包（复用 Dify 已有栈）。

## 5. 依赖与前提

- 依赖上游已落地的 `useExternalStoreRuntime` + `AssistantRuntimeProvider` + converter（`preview-message-converter.ts`）骨架。
- Markdown 渲染复用 `app/components/base/markdown`（+ `markdown-blocks/shiki-highlight.tsx`）。
- 视觉规范遵循 `web/CLAUDE.md`：Dify token、iconify、dify-ui primitive、focus indicator。

## 6. 验收方式

- 前端 Vitest/RTL：新增组件级测试（空状态切换、复制反馈、markdown 渲染挂载、工具卡片并入）；沿用 `web/docs/test.md` 政策。
- 真实浏览器：起 dev 服务，在 preview 面板发消息，核对 markdown 渲染、空状态、复制、滚动、深浅色（沿用本会话已验证的服务）。
- `tsc --noEmit` 零错误。

## 7. 已定决策（2026-08-30 用户拍板，原开放问题收敛）

1. **ActionBar 按钮**：重生成/编辑/反馈**不做**（单向 SSE，重生成会污染 transcript；preview 是测试非真实对话）。只做复制 + 导出。
2. **模型选择器（F-10）**：**仅展示**当前 Agent 配置的模型，**不可切换**（切换语义/回写留后续）。
3. **模式标签**：Write/Learn/Code/From Drive/From Calendar **省略**（demo 里本就是装饰性 tab）。
4. **空状态**：文案走 i18n（`web/i18n/en-US/` 落 key + 同步各 locale）；Sparkle 图标用 `i-ri-sparkling-fill`。
5. **Claude 配色落地**：采**策略 B——preview 作用域专属 CSS 变量**（canvas/accent/user-bubble/border + 暗色），不污染全局 Dify token。详见[前端 TRD](../03-TRD/agent-preview-chatgpt-ui-frontend.md) 核心设计。
