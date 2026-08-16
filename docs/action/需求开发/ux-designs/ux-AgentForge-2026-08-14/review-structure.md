# UX Structure & Consistency Review — Agent Console MVP

> 主会话执行 | 结构与一致性 | 2026-08-14

## 总体

两份 spine 结构清晰、段落合规，sources 与 memlog 决策一致。主要一致性问题是组件命名在 DESIGN.md 与 EXPERIENCE.md 之间不统一，其次是 DESIGN token 表达方式与下游可解析性、以及 Build/Preview 与“单一调试”叙述之间存在轻微张力需要收口。

## Findings

### Medium

**组件命名跨 spine 不一致** (DESIGN.md `## Components` / EXPERIENCE.md `## Component Patterns`)
Configure Panel vs Orchestrate Sections、Debug/Preview Panel vs Debug Header、Save/Publish Area vs Save/Publish Bar 指同物但名字不同。
Fix: 采用统一命名集，两个 spine 逐一对齐。

**Build/Preview 与“调试”叙述并存易生歧义** (EXPERIENCE.md Foundation/Debug Header)
Foundation 说复用 Preview/Build surface，Debug Header 又强调单一调试语义与配置来源提示；memlog 早期有“收敛 Build/Preview/Publish”假设但最终决定保留原位。
Fix: 明确表述“保留现有 Build/Preview 入口位置，但 P0 以已保存配置的单一调试为主路径，未接通模式 disabled”，消除收敛与保留之间的张力。

### Low

**DESIGN token 用散文 note，弱化契约性** (DESIGN.md frontmatter)
与 rubric 第 2 项同源。Fix: 改为可解析的现有 token 名。

**EXPERIENCE 未按名引用 DESIGN 状态色 token** (EXPERIENCE.md State Patterns)
Fix: 状态处理按 `{colors.*}` 引用，保持跨 spine 绑定。

**Open Questions 与 memlog 已决项无冲突，但存在可提升项** (EXPERIENCE.md `## Open Questions`)
第 3 条（Published/Draft 与待配置/可调试并存）实际已是需澄清的真实风险，建议升级为需在实现前确认，而非纯 assumption。
Fix: 标注该项为实现前必须澄清。

## Mechanical notes

- frontmatter sources 相对路径正确解析。
- 术语表跨 spine 与 PRD/TRD 一致。
- 段落顺序与必备段落均合规。
- 主要机械问题为组件命名统一。
