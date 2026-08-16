# UX Traceability Review — Agent Console MVP

> 主会话执行 | brief / PRD / TRD / roadmap 对照 | 2026-08-14

## 总体

已确认的核心决策在 spine 中均有承接：最小侵入复用、边改边测、保存后新会话、内部机制不外露、未接通能力保留并禁用、独立 Roster、停止中性化。主要追踪缺口是 Roster 列表状态覆盖不完整、US 编号未映射，以及若干 PRD 边界（工作室默认列表不重复、多租户隔离、Agent/App 映射对用户不可见）在 spine 中隐含但未显性落到验收可核对的位置。

## 覆盖判断

| 需求（来源） | Spine 承接 | 状态 |
|---|---|---|
| 创建后不 404（brief/PRD FR-002/003） | IA + Flow 1 | 覆盖 |
| 独立 `/agents` 可见并重进（PRD US-2/FR-013/014） | IA + Flow 4 | 部分（缺列表状态，见下） |
| 边改边测（memlog 决策） | Flow 2 + 双栏 Foundation | 覆盖 |
| 保存生成有效配置、未保存不生效（PRD FR-020..027） | 配置状态机 | 覆盖 |
| 保存后新会话（memlog 决策） | State Patterns 会话策略 + Flow 2 | 覆盖 |
| 流式/多轮/停止（PRD FR-030..055） | 调试状态机 + Flow 1/3 | 覆盖 |
| 停止中性化 agent_stopped（PRD FR-053） | stopped 状态 + Flow 3 | 覆盖 |
| 未接通能力保留并禁用（memlog 决策） | Orchestrate Sections + Debug Header | 覆盖 |
| Agent/App 映射对用户不可见（TRD §7） | Foundation 术语规则 | 覆盖（内部） |
| 工作室默认列表不重复 Agent V2（PRD §5.3） | 未显性出现 | 缺口 |
| 多租户/权限隔离（PRD §12） | Accessibility/Foundation 提“不外露”，无独立体验落点 | 部分 |

## Findings

### High

**Roster 列表状态未完整落地** (EXPERIENCE.md `## State Patterns`)
PRD 要求 `/agents` 具备 loading/empty/error/permission-denied，DESIGN Roster Item 也隐含，但状态表只覆盖 Configure。
Fix: State Patterns 增加 Roster 段（与 rubric 第 4 项一致）。

### Medium

**工作室默认列表不重复展示 Agent V2 未在体验层显性化** (EXPERIENCE.md `## Information Architecture`)
这是 PRD 明确边界，spine 只写了独立 Roster 是主入口，未声明工作室默认网格排除 Agent V2 的用户可见后果。
Fix: 在 IA 或 Inspiration/Anti-patterns 明确“Agent V2 不出现在工作室默认应用网格”，避免实现时两处都展示。

**US 编号到 Flow/Surface 的映射缺失** (EXPERIENCE.md 全局)
下游难以逐条核对 US-1..US-8 覆盖。
Fix: 建立 US → Flow/State 映射（与 rubric 第 1 项一致）。

### Low

**多租户隔离缺用户可见落点** (EXPERIENCE.md `## Accessibility Floor` / Foundation)
隔离主要是后端与安全职责，但“无权限/跨租户”在体验层只在无障碍段提到不外露。
Fix: 结合 Roster/Detail 的 permission-denied 状态统一表述受控不可发现处理，不新增体验复杂度。

**Suggested Questions / Working Directory / Chat Features 的 P0 处置未逐一标注** (EXPERIENCE.md Debug Header / IA)
spine 已说“未接通则 disabled 并说明”，但未逐项点名这几个现有入口。
Fix: 在 Open Questions 或 Debug Header 明确这几个入口在 P0 的默认处置，避免实现时遗漏。
