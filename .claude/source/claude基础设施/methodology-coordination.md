# Matt Pocock Skills / BMAD 协同方案

本文档说明当前 Claude 基础设施如何参考并协同两类外部方法论：

- Matt Pocock Skills：小型、可组合、工程纪律导向的 skills 集合。
- BMAD Method / BMAD Planning Orchestrator：面向复杂工作的分析、规划、方案化、实施交接方法。

本仓当前不直接复制或安装外部插件；先把协同方式纳入计划和边界，后续如需安装应单独确认。

## 1. 方法论定位

| 方法论                       | 适合解决的问题                                                                                            | 在本仓中的定位                                                                         |
| ---------------------------- | --------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| Matt Pocock Skills           | 需求澄清、领域语言、spec、tickets、TDD、诊断、代码设计、代码 review                                       | 作为工程工作流和 skill 设计参考，适合小到中型开发任务                                  |
| BMAD                         | 大型需求的 Analysis → Planning → Solutioning → Implementation-handoff、并行 workstreams、handoff manifest | 作为大型迁移/史诗级任务的规划与交接参考，适合 Agent SDK 接入、旧 workflow 清理等大任务 |
| Dify repo-local Claude infra | Dify → AgentForge 的项目特定规则、agents、commands、workflows、hooks                                      | 作为最终执行和项目约束层                                                               |

## 2. 集成原则

1. 不盲目 vendor 外部技能库；先用本仓 `.claude` 固化项目特定流程。
2. 外部方法论只做参考或插件协同，不覆盖 Dify 项目规则。
3. Matt 风格用于“把任务做小、问清楚、写 spec、TDD、review”。
4. BMAD 风格用于“大型工作先规划，不直接编码；输出可交接 story / manifest / wave”。
5. Dify-specific rules、tenant boundary、AgentForge target 是更高优先级约束。
6. 如果未来安装 mattpocock-skills 或 BMAD plugin，需要避免与本仓命令名冲突。

## 3. Matt Pocock Skills 协同设计

### 3.1 可参考能力

- `grill-with-docs`：在实现前通过问题澄清需求，同时沉淀领域语言和决策。
- `to-spec`：把当前对话/计划整理成 spec。
- `to-tickets`：把计划拆成可执行、带依赖边的 tickets。
- `implement`：按 spec/tickets 实现，并结合 TDD 和 review。
- `tdd`：红绿重构，用测试反馈约束实现。
- `diagnosing-bugs`：复现 → 最小化 → 假设 → instrumentation → fix → regression test。
- `codebase-design`：关注深模块、清晰 seam、可测试接口。
- `code-review`：按 Standards 与 Spec 两轴并行审查。
- `handoff`：把上下文压缩成可交接文档。

### 3.2 映射到本仓流程

| Matt 能力       | 本仓映射                                                                          |
| --------------- | --------------------------------------------------------------------------------- |
| grill-with-docs | 大任务进入 `/dify:agent-sdk-plan` 或 `/dify:scan-deletion` 前的澄清阶段           |
| to-spec         | 输出到 `.claude/source/claude基础设施/` 或后续 `docs/action` 的 spec/decision log |
| to-tickets      | Phase 任务拆解，形成 implementation slices                                        |
| implement       | 本仓仍由具体 command/agent 执行，遵循 Dify rules                                  |
| tdd             | 纳入 `dify-test-strategy` 和 frontend/backend commands                            |
| diagnosing-bugs | 可作为后续新增 `/dify:diagnose-bug` 的参考                                        |
| codebase-design | 与 `deep-modules.md`、`clean-architecture`、`architecture-drift-auditor` 对齐     |
| code-review     | `/dify:review-changes` 增加 Standards / Spec 双轴                                 |
| handoff         | 与 `migration-decision-log`、BMAD handoff manifest 协同                           |

### 3.3 建议新增本地能力

后续可新增：

- `dify-grill-with-docs` skill：Dify 专用需求澄清和领域语言沉淀。
- `dify-to-spec` command：把对话整理为 spec 或 decision log。
- `dify-to-tickets` command：把计划拆为小任务和依赖。
- `dify-diagnose-bug` command：复现和最小化 bug。

## 4. BMAD 协同设计

### 4.1 可参考能力

BMAD Planning Orchestrator 的重点是：

1. 只做 planning/orchestration，不直接写代码。
2. 生命周期：Analysis → Planning → Solutioning → Implementation-handoff。
3. 根据任务大小选择 Quick Flow / BMad Method / Enterprise。
4. 用一个架构约束防止语义冲突。
5. 把 stories 切到互不冲突的文件范围。
6. 按 dependency waves 安排并行开发。
7. 输出 tool-agnostic handoff manifest。

### 4.2 映射到本仓流程

| BMAD 能力              | 本仓映射                                                                                  |
| ---------------------- | ----------------------------------------------------------------------------------------- |
| Analysis               | `deletion-impact-scanner`、`api-surface-diff`、`docs-action-curator`                      |
| Planning               | `/dify:agent-sdk-plan`、`agent-sdk-integration-planner`                                   |
| Solutioning            | `architecture-drift-auditor`、`agent-runtime-security-reviewer`、target architecture docs |
| Implementation-handoff | `migration-decision-log`、handoff manifest、tickets/waves                                 |
| Quick Flow             | 小型 bugfix / 单 API 改动                                                                 |
| BMad Method            | 中型迁移 / 删除 / API 对齐                                                                |
| Enterprise             | Agent SDK runtime、全局 workflow removal、安全架构                                        |

### 4.3 建议新增本地能力

后续可新增：

- `/dify:bmad-plan <initiative>`：对大型任务输出 BMAD 风格 planning artifact。
- `.claude/agents/handoff-manifest-planner.md`：把大型计划拆成 disjoint file stories 和 dependency waves。
- `.claude/workflows/bmad-planning.js`：Analysis → Planning → Solutioning → Implementation-handoff。
- `.claude/source/claude基础设施/handoff-manifest-template.md`：交接模板。

## 5. 更新后的任务分层

### 小任务

使用本仓 commands + Matt 风格 TDD/review：

```text
clarify if needed → implement small slice → targeted validation → /dify:review-changes
```

### 中型任务

使用本仓 scan/plan + spec/tickets：

```text
/dify:scan-deletion or /dify:api-surface-diff
  ↓
Matt-style spec/tickets
  ↓
implementation slices
  ↓
review + validation
```

### 大型任务

使用 BMAD 风格 planning-only handoff：

```text
Analysis
  ↓
Planning
  ↓
Solutioning
  ↓
Implementation-handoff manifest
  ↓
按 waves 执行 stories
  ↓
每个 story 独立 review / validation
```

## 6. 对 Task1 已落地产物的影响

Task1 已落地的 rules、core agents、core commands 方向正确，不需要回滚。

建议做小幅增强：

1. `/dify:review-changes` 增加 Standards / Spec 双轴 review 表述。
2. `agent-sdk-integration-planner` 增加 BMAD 风格 handoff manifest / dependency waves 输出建议。
3. `.claude/README.md` 增加外部方法论协同说明。
4. 后续新增 skills 时，加入 Matt 风格的澄清、spec、tickets、TDD、diagnosis 能力。
5. 后续新增 workflows 时，加入 BMAD planning-only workflow，不让 BMAD 直接执行代码。

不建议现在做：

- 不直接安装外部插件。
- 不复制外部仓库完整 skills。
- 不把 BMAD 变成默认所有任务入口。
- 不让外部方法论覆盖 Dify-specific safety rules。
