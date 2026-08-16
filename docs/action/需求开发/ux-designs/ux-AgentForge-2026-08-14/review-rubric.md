# Spine Pair Review — Agent Console MVP

> 主会话执行（子 Agent 因模型授权失败改由主会话验证）| 2026-08-14

## Overall verdict

Spine pair 整体结构完整、形态合规，状态机和关键旅程覆盖扎实，忠实反映了“最小侵入复用 + 边改边测”的已确认决策。主要风险集中在两点：DESIGN.md 的 token 全部用中文散文 `note` 描述而非引用现有 Dify semantic token 名，下游无法机械解析；EXPERIENCE.md 缺少 Roster surface 的空/加载/错误/无权限状态系统覆盖，而这是 brief/PRD 明确要求的 P0 surface。其余为组件命名跨 spine 不一致和需求编号追踪缺失等中低级问题。无 broken 项。

## 1. Flow coverage — adequate

检查：从 sources（brief / PRD / TRD）提取需求，核对 EXPERIENCE.md Key Flows。四条 Flow 均有具名 protagonist（林涛）、编号步骤、climax beat 和 failure 分支。

### Findings

- **medium** Key Flow 未回指 PRD 的 US-1..US-8 编号 (EXPERIENCE.md `## Key Flows`)。US-2“浏览独立列表”没有专门 flow，仅在 Flow 4 顺带覆盖；下游难以逐项确认 US 覆盖。_Fix:_ 每条 Flow 标注覆盖的 US 编号，并为 Roster 浏览/筛选补一条轻量 flow 或在 Flow 4 显式标注 US-2。

## 2. Token completeness — thin

检查：提取 DESIGN.md frontmatter 全部 token 与 prose 中 `{path.to.token}` 引用。components 中 `{colors.surface-panel}`、`{colors.border-panel}`、`{rounded.panel}`、`{typography.meta}` 均在 frontmatter 定义，解析通过。

### Findings

- **high** 所有 color / typography / rounded token 用中文 `note`（如 `继承现有 background-body token`）描述，未给出可机械解析的真实 token 名或 hex (DESIGN.md frontmatter `colors`/`typography`/`rounded`)。UI-system 继承允许按名引用，但必须是下游能直接用的 token 标识符，而非散文说明。_Fix:_ 将 `note` 改为现有 Dify semantic token 名，例如 `surface-body: background-body`、`text-primary: text-text-primary`、`accent: state-accent-solid`、`panel: rounded-lg`，让下游可直接映射。
- **low** prose 状态色提到 “activity 语义”“tertiary/disabled 语义”，但 frontmatter 未定义对应 token（仅有 accent/success/warning/destructive/text-tertiary）(DESIGN.md `## Colors`)。_Fix:_ 补 `activity` 与 `disabled` token 或改用已定义 token 表述。

## 3. Component coverage — thin

检查：提取两个 spine 中的组件名并配对。

### Findings

- **medium** 组件命名跨 spine 不一致：DESIGN.md 用 Configure Panel / Debug-Preview Panel / Save-Publish Area，EXPERIENCE.md 用 Orchestrate Sections / Debug Header / Save-Publish Bar (DESIGN.md `## Components` vs EXPERIENCE.md `## Component Patterns`)。_Fix:_ 统一组件名，两个 spine 使用同一命名集。
- **medium** DESIGN.md 的 Inline Status 在 EXPERIENCE.md 无行为规范；EXPERIENCE.md 的 Chat Composer、Message and Reasoning 在 DESIGN.md 无独立视觉行。_Fix:_ 为每个组件在两个 spine 各补一行，或在 Debug Panel 视觉行内显式含 Composer 与 Message/Reasoning。

## 4. State coverage — adequate

检查：遍历 IA surface 的应有状态。Configure 的配置状态（loading/load_error/needs_configuration/clean/dirty/saving/save_error/pending_new_session）与调试状态（unavailable/idle/starting/streaming/stopping/completed/stopped/failed/restoring/recover_error）覆盖充分，停止与失败区分清晰。

### Findings

- **high** Roster surface 的 empty / loading / error / permission-denied 未进入 State Patterns 表 (EXPERIENCE.md `## State Patterns`)，尽管 DESIGN.md Agent Roster Item 与 brief/PRD 明确要求 `/agents` 具备这些状态。_Fix:_ 在 State Patterns 增加 Roster 段，列出空态（引导创建）、加载、查询失败重试、无权限受控展示。
- **low** 权限拒绝 / 资源不存在虽在 Foundation 描述，但未作为统一状态在表中呈现。_Fix:_ 增加一行 not_found/permission_denied 的受控处理。

## 5. Visual reference coverage — n/a

`mockups/`、`wireframes/`、`imports/` 均为空；快速路径尚未生成 key-screen mock，属预期。Finalize 阶段将补关键页面参考。无 orphan。

## 6. Bloat & overspecification — strong

EXPERIENCE.md 以表格为主，prose 克制，无源文档大段复述。DESIGN.md 保持编辑声音且不写死像素。整体无明显冗余；DESIGN token 反而偏欠规格（见第 2 项）。

## 7. Inheritance discipline — adequate

sources frontmatter 相对路径解析正确；术语表跨 spine 与 PRD/TRD 一致（Agent/配置/调试/会话；内部概念不外露）。

### Findings

- **low** EXPERIENCE.md 未用 `{path.to.token}` 引用 DESIGN.md 状态色 token (EXPERIENCE.md `## State Patterns`/`Accessibility Floor`)。_Fix:_ 状态处理提及颜色语义时按名引用 DESIGN token。
- **medium**（与第 1 项相关）UJ 名未逐字对应 sources 的 US 编号。_Fix:_ 见第 1 项。

## 8. Shape fit — strong

DESIGN.md 段落顺序符合 canonical（Brand & Style → Colors → Typography → Layout & Spacing → Elevation & Depth → Shapes → Components → Do's and Don'ts）。EXPERIENCE.md 八个必备段落齐全，Inspiration & Anti-patterns、Responsive & Platform 因触发条件成立而合理出现，Surface Closure 与 Open Questions 属合理自创段落。

## Mechanical notes

- 组件命名在两个 spine 之间存在偏差，建议统一命名集。
- DESIGN.md token 采用散文 `note`，下游无法直接解析为 token 标识。
- Key Flow 与 PRD US 编号未建立映射。
- `[ASSUMPTION]` 标记集中在 Interaction Primitives、Responsive 与 Open Questions，均为非阻塞，去向清晰。
