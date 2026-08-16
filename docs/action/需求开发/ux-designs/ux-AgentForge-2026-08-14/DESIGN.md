---
name: Agent Console MVP
description: AgentForge 桌面 Web Agent 配置与调试工作台；继承现有 Dify UI，仅定义 MVP 状态与可用性增量。
status: final
created: 2026-08-14
updated: 2026-08-15
sources:
  - ../../01-需求池/brief-agent-console-mvp-2026-08-14/brief.md
  - ../../02-PRD/agent-console-mvp.md
  - ../../03-TRD/agent-console-mvp.md
colors:
  # 全部按名继承现有 Dify semantic token（web/ 设计系统），下游直接映射；不新增硬编码色。
  surface-body: background-body
  surface-panel: components-panel-bg
  border-panel: components-panel-border
  text-primary: text-text-primary
  text-secondary: text-text-secondary
  text-tertiary: text-text-tertiary
  text-disabled: text-text-disabled
  accent: state-accent-solid
  activity: text-text-accent
  success: text-text-success
  warning: text-text-warning
  destructive: text-text-destructive
  neutral: text-text-secondary
typography:
  heading: system-md-semibold
  body: system-sm-regular
  label: system-sm-medium
  meta: system-xs-regular
  meta-strong: system-xs-medium
rounded:
  panel: rounded-lg
  control: rounded-md
spacing:
  workspace-gap: 4px
  panel-padding: 16px
components:
  configure-panel:
    background: '{colors.surface-panel}'
    border: '{colors.border-panel}'
    radius: '{rounded.panel}'
  debug-panel:
    background: '{colors.surface-panel}'
    border: '{colors.border-panel}'
    radius: '{rounded.panel}'
  status-inline:
    typography: '{typography.meta}'
    note: 文字与图标共同表达状态，不只依赖颜色
---

## Brand & Style

Agent Console MVP 不创建新的 AgentForge 品牌层。视觉身份继承现有 Dify Web 与 `@langgenius/dify-ui`，沿用既有主题、颜色、字体、圆角、阴影、表单、聊天、侧栏和反馈组件。

本 DESIGN.md 只规定现有系统上的增量：配置状态、运行状态、未接通能力状态和配置版本提示。整体姿态是企业级生产力控制台：准确、克制、可诊断，不用消费级拟人化装饰掩盖技术状态。

视觉设计目标：

- 保持现有 Agent V2 Configure 页面熟悉度；
- 不通过视觉重塑扩大 MVP；
- 让用户持续看懂“配置是否保存”“调试使用哪份配置”“运行处于什么状态”；
- 未接通能力保留原位，但视觉上明确不可用原因。

## Colors

所有颜色继承现有 Dify semantic tokens，不新增硬编码品牌色。

状态色规则：

- **待配置、未保存、正在停止**：使用现有 warning/attention 语义，但必须同时有文字。
- **已保存、已完成、可调试**：使用现有 success 语义，但避免大面积绿色填充。
- **运行失败、保存失败**：使用现有 destructive 语义。
- **已停止**：使用中性状态，不使用 destructive 红色。
- **暂未接入**：使用 tertiary/disabled 语义，不伪装成错误。
- **正在连接、正在响应、保存中**：使用 accent 或 activity 语义，并尊重 reduced motion。

状态不能只靠颜色区分；每个状态必须有文本，必要时配现有图标。

## Typography

完全继承当前 Dify 字体和排版等级：

- 面板标题：现有 `system-md-semibold` 或相邻页面同级 token；
- 配置项和操作：现有 `system-sm-*`；
- 状态、帮助和版本信息：现有 `system-xs-*`；
- 不新增 Display 字体，不用大标题或营销式 Hero。

状态文案应简短完整：

- “有未保存更改”
- “已保存，可调试”
- “当前调试使用已保存配置”
- “正在停止”
- “已停止”

## Layout & Spacing

继承现有 `AgentConfigureWorkspace` 双栏布局：

- Workspace gap：4px；
- 左配置面板：现有 `max-w-140 min-w-90 flex-[0_0_min(41.08280255%,560px)]`；
- 右调试面板：占剩余空间，维持现有 `min-w-105`；
- 面板 padding、ScrollArea、底部固定操作区保持现状。

不在 MVP 新增可拖动分隔条。若现有实现已支持附加 side panel，则继续沿用。窄窗口不强行重新设计移动端；具体切换策略见 EXPERIENCE.md。

## Elevation & Depth

继承现有面板边框、渐变和阴影：

- 左侧配置面板沿用 `components-panel-bg` 与半像素边框；
- 右侧 Chat surface 沿用当前背景渐变和 shadow；
- 状态提示优先使用 inline text、现有 banner/alert，不新增悬浮卡片层级；
- Toast 只做瞬时反馈，持续状态必须留在页面。

## Shapes

继承现有 Dify 圆角系统：

- 主面板 `rounded-lg`；
- 按钮、输入和 segmented control 沿用现有 radius；
- 状态标签若使用 badge，保持现有 pill 规范；
- 不新增特殊 Agent 形状语言。

## Components

> 组件命名与 EXPERIENCE.md `## Component Patterns` 保持同一命名集：Orchestrate Panel / Orchestrate Section / Save Bar / Debug Panel（含 Debug Header、Chat Composer、Message & Reasoning）/ Agent Roster Item / Inline Status。

### Orchestrate Panel

复用现有 `AgentOrchestratePanel`：Header、ScrollArea、Model、Prompt、Skills、Files、Tools、Knowledge、Advanced、底部操作区全部保留原位。

视觉增量：

- 底部操作区持续显示配置状态；
- 已接通 section 维持当前视觉。

### Orchestrate Section

单个配置分区（Model / Prompt / Skills / Files / Tools / Knowledge / Advanced）。

视觉增量：

- 未接通 section 保留，但标题/入口呈 disabled 语义，并附“暂未接入当前 Agent Runtime”，使用 `{colors.text-disabled}` / `{colors.text-tertiary}`；
- 禁用态保持可读，不能仅降低到不可辨识透明度。

### Save Bar

保留现有 Publish Bar 的位置和整体外观，不删除组件；MVP 的主动作是“保存”。如果 Publish 仍可见，必须与保存语义明确区分，不能让用户误认为调试前必须发布。

状态呈现（配色引用 `## Colors` 规则）：

- 待配置：`{colors.warning}` + 说明缺失必要项；
- Dirty：“有未保存更改”，`{colors.warning}`；
- Saving：“正在保存…”，`{colors.activity}`；
- Saved：“已保存，可调试”，`{colors.success}`；
- Error：“保存失败，修改仍保留” + 重试，`{colors.destructive}`。

### Debug Panel

复用现有 Preview surface、Header、Chat renderer、Reasoning、Input、Stop、Working Directory、Chat Features 和 Build/Preview 入口的位置。P0 以“已保存配置的单一调试”为主路径；保留的模式入口位置不变，未接通模式 disabled。

- **Debug Header**：持续展示当前调试配置来源；Dirty 时显示“当前仍使用已保存配置”，`{colors.warning}`；保存后显示“下一条消息将使用新配置并开始新会话”；运行状态显示在 Header 或输入区附近，不只用 Toast；未接通模式/能力保留原位但 disabled 并解释原因。
- **Chat Composer**：输入框、发送/停止按钮。运行中禁用发送并保持可读；停止用中性语义。
- **Message & Reasoning**：流式文本增量、可折叠 Reasoning；`agent_stopped` 用中性“已停止”样式，`{colors.neutral}`，失败用 `{colors.destructive}`。

### Agent Roster Item

复用现有 Agent roster card/list 样式。P0 必须清晰展示：

- 名称、图标；
- 描述或角色；
- 配置状态：待配置 / 可调试；
- 最近更新时间（数据可用时）；
- 主点击区域进入 Configure。

Roster 列表容器还需覆盖空态、加载态、错误态和无权限态（行为见 EXPERIENCE.md State Patterns）：空态用 `{colors.text-tertiary}` 说明并提供创建入口；错误态提供重试；无权限/不存在按受控不可发现处理，不泄露资源信息。

不新增运行图表或能力计数。

### Inline Status

使用 `{components.status-inline}`：图标 + 文本。持续状态位于相关 surface 内；Toast 只补充结果，不作为唯一反馈。

## Do's and Don'ts

| Do | Don't |
|---|---|
| 继承现有 Dify UI tokens 和组件 | 为 MVP 重新定义品牌色、字体或组件体系 |
| 保留现有面板和能力位置 | 为简化实现删除现有能力入口 |
| 未接通能力 disabled 并说明原因 | 让用户配置后才发现运行不生效 |
| 配置状态和运行状态分开表达 | 用一个模糊“Agent 状态”覆盖全部语义 |
| “已停止”使用中性视觉 | 将用户停止显示成红色系统错误 |
| 持续状态放在页面内 | 只用短暂 Toast 表达保存/运行事实 |
| 明暗主题都使用 semantic tokens | 新增只适配单一主题的硬编码颜色 |
| Spinner/动画尊重 reduced motion | 用持续闪烁或大面积动画表示 streaming |
