# UX Accessibility Review — Agent Console MVP

> 主会话执行 | WCAG 2.2 AA · 桌面 Web | 2026-08-14

## 总体

Accessibility Floor 段落已覆盖大部分关键点：状态非颜色依赖、streaming 节流 live region、Stop 语义、disabled 原因可读、错误焦点转移、reduced motion、内部细节不外露。属于较强基线。剩余问题是双栏焦点管理、pending-new-session 提示的播报，以及国际化下状态句容器的具体约束需要写死为可实现规则。

## Findings

### High

**双栏焦点与 landmark 未明确** (EXPERIENCE.md `## Interaction Primitives` / `## Accessibility Floor`)
当前只说 Tab 顺序按 DOM 阅读顺序，但双栏工作台需要明确 landmark/region 划分，否则屏幕阅读器用户难以在“配置”和“调试”两大区之间快速跳转。
Fix: 为左右面板各定义带 accessible name 的 region（如“Agent 配置”“Agent 调试”），并提供区域间跳转能力（skip link 或标题导航）。

### Medium

**pending-new-session 提示的可感知性未定义** (EXPERIENCE.md `## State Patterns` 保存后会话策略)
保存后“下一条消息将使用新配置并开始新会话”是关键上下文变化，视觉提示已定义，但未说明如何让屏幕阅读器用户获知。
Fix: 该提示进入非侵入 status region 播报一次，且在 composer 附近有持久可读文本，不只依赖顶部瞬时提示。

**streaming 期间 Stop 与输入禁用的播报** (EXPERIENCE.md `## State Patterns` 调试状态)
starting/streaming/stopping 会禁用发送，但未定义如何向辅助技术表达“为何此刻不能发送”。
Fix: 发送按钮在这些状态使用 disabled + accessible 说明，或用 busy 语义；Stop 出现时确保焦点不丢失。

**状态句国际化容器约束缺可操作规则** (EXPERIENCE.md `## Responsive & Platform`)
已说“不用固定像素容器承载状态句”，但未给出中英文长度差异下的换行/截断规则。
Fix: 明确状态区域允许多行、不截断关键信息，测试中英文最长态。

### Low

**Reasoning disclosure 键盘操作细节** (EXPERIENCE.md `## Component Patterns` Message and Reasoning)
已要求暴露 expanded/collapsed，但未明确键盘可达。
Fix: disclosure 使用原生可聚焦 button 语义，键盘可展开/收起。

**“回到最新”控件的可达性** (EXPERIENCE.md `## Interaction Primitives`)
上翻后提供“回到最新”，未定义其可聚焦性与播报。
Fix: 该控件可键盘聚焦并有明确 accessible name。
