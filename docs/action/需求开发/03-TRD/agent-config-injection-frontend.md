# Agent 配置注入（第一刀） — 前端 TRD

> 状态: 已完成 | 日期: 2026-09-01
>
> 已交付（分支 `feat/agent-config-injection`，前端 413 测试通过）：F-1 工具白名单入口、F-2 采样参数隐藏；F-3 开场白归位评估后不做。
> 附注（事实校准 2026-09-07）：generated Agent `AgentSoulConfig` 已包含 `sdk`，因此“generated 缺 sdk”已解决；契约生成体系的可重复性与 Publish 契约 split-brain 仍未解决，继续由 [contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md) 承接。

> **代码基线**：落点在 2026-08-31 对 `web/features/agent-v2` 查实。**文档不等同代码事实**——实现前回查 `conversions.ts` / `form-state.ts` / `orchestrate/**` 当前结构。

## 关联文档

- PRD: [agent-config-injection](../02-PRD/agent-config-injection.md)
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- 后端 TRD: [agent-config-injection-backend](./agent-config-injection-backend.md)
- 需求来源: [agent-config-injection](../01-需求池/agent-config-injection.md)

## 概述

本文档覆盖"让编辑者能在配置页操作第一刀注入的字段"的**前端方案**。后端第一刀会注入 `sdk.allowed_tools / max_turns / effort` 等，但前端配置页**目前没有对应入口**（查实：`FormState` 无 `sdk` 字段、`formStateToAgentSoulConfig` 不写 `sdk`），编辑者改不了、永远吃 baseConfig 默认值。本文档规划三件事：

1. **新建 sdk.* 配置区**（工具白名单 / max_turns / effort）——最大 gap，让编辑者能操作 L2 参数。
2. **采样参数隐藏**（决策 4）——现 UI 暴露温度/top_p，但注入时被丢弃（配了不生效），应隐藏。
3. **开场白 / 建议问题入口归位**（决策 20）——现落在 preview 聊天侧栏，评估是否移入配置列。

**不覆盖**：HITL 审批 UI / AskUserQuestion 问题选项 UI、工具实时渲染 reducer、限流提示——这些属 HITL 双向通道那一批（后端 TRD 设计三配套的前端项），单独出文档；permission 菜单（决策 5）依赖后端去 bypass，本期后端未做，前端也不做（见"边界与依赖"）。

## 现状事实基线（代码查实 2026-08-31）

**配置状态与转换层**（`web/features/agent-v2/agent-composer/`）：
- `FormState`（[form-state.ts:116-128](../../../../web/features/agent-v2/agent-composer/form-state.ts)）字段：`configNote / prompt / model / appFeatures / skills / files / tools / knowledgeRetrievals / envVariables / toolSettings`——**无 `sdk`**。
- `defaultAgentSoulConfigFormState`（form-state.ts:130-139）——**无 sdk 默认值**。
- `formStateToAgentSoulConfig`（[conversions.ts:560-597](../../../../web/features/agent-v2/agent-composer/conversions.ts)）写 `prompt/model/tools/app_features/knowledge/env/config_skills/config_files/config_note`——**无 `sdk:` 分支**，`AgentSoulSdkConfig` 只从 `...baseConfig` 透传默认值。
- `agentSoulConfigToFormState`（conversions.ts:599-620）反向同理，不读 `config.sdk`。
- store-modules（`store-modules/`）：`model / prompt / tools / env / skills / files / knowledge / app-features`——**无 sdk 模块**。

**orchestrate 配置区**（`web/features/agent-v2/agent-detail/configure/components/orchestrate/`）：
- 入口 `index.tsx` 固定顺序渲染：Model → Prompt → Skills → Files → Tools → Knowledge → **AdvancedSettings**，底部 PublishBar。全部默认可见、无 per-section flag。
- `AgentAdvancedSettings`（[advanced/index.tsx](../../../../web/features/agent-v2/agent-detail/configure/components/orchestrate/advanced/index.tsx)）：已是折叠区（`defaultOpen={false}`），当前只挂 `AgentEnvEditor` + flag-gated `AgentContentModerationSettings`。**sdk.* 配置区的自然落点**。
- 采样参数：`model-config/field.tsx:56` 的 `ModelParameterModal`（均衡器按钮触发）暴露温度/top_p 等，有 `readonly` 参数。
- 开场白/建议问题：`preview/chat-features-panel.tsx`（在 preview 聊天侧栏，非 orchestrate 配置列）。

**feature flags**（[feature-flags.ts](../../../../web/features/agent-v2/agent-detail/configure/feature-flags.ts)）：4 个全 `false`——`ENABLE_AGENT_CLI_TOOLS`、`ENABLE_AGENT_CONTENT_MODERATION`、`ENABLE_AGENT_WORKFLOW_TOOLS`（dead）、`ENABLE_AGENT_PUBLISH`（unused）。

**后端契约对照**（`AgentSoulSdkConfig`，`api/models/agent_config_entities.py`）：
```
max_turns: int = 200 (ge=1, le=1000)
max_budget_tokens: int | None = None
effort: Literal["low","medium","high"] = "high"
permission_mode: Literal["default","plan","acceptEdits"] = "default"   # 闭集，排除 bypass
allowed_tools: list[str] = []
disallowed_tools: list[str] = []
```
后端第一刀实际注入的（[config_injection.py](../../../../api/core/agent_sdk/config_injection.py) `build_launch_options_config`）：`allowed_tools / max_turns / effort`（+ system_prompt append）。`permission_mode` 后端第一刀**未做**（仍硬编码 bypass）；`disallowed_tools`（决策 7 不暴露）、`max_budget_tokens`（决策 10 保持 None）不做 UI。

## 核心设计

### F-1 sdk.* 配置区（工具白名单 / max_turns / effort）

**范围**（对齐后端第一刀实际注入 + 决策 UI 取舍）：

| 字段 | 决策 | 前端 UI |
|---|---|---|
| `sdk.allowed_tools` | 6 | ✅ 做：Claude Code 内置工具选择入口；具体清单与 visible/hidden/disabled/dependency 分类引用 `agent-composer/builtin-tools.ts`，本文不复制固定名单。注意该历史字段当前同时驱动 runtime 的 `tools` 与 `allowed_tools`；完整权限语义拆分归 HITL/permission 需求 |
| `sdk.max_turns` | 8「不在 UI 暴露」 | ❌ 不做 UI（注入默认 200，后端已兜底） |
| `sdk.effort` | 9「不在 UI 暴露」 | ❌ 不做 UI（注入默认 high） |
| `sdk.permission_mode` | 5 菜单机制 | ❌ 不做（依赖后端去 bypass + HITL，本期未做） |
| `sdk.disallowed_tools` | 7「不暴露」 | ❌ 不做 |
| `sdk.max_budget_tokens` | 10「保持 None」 | ❌ 不做 |

> **重要收敛**：决策 8/9 明确 max_turns/effort **不在 UI 暴露**（"轮次对普通编辑者难理解"），只做注入默认值——后端已在 `build_launch_options_config` 注入。所以**前端 F-1 实质只做 `allowed_tools` 一个入口**。这与前端调查提的"sdk.* 整块缺失"是同一 gap，但按决策，UI 只需补 `allowed_tools`；max_turns/effort 是"后端注入、前端不配"。

**关键澄清（避免混淆）**：orchestrate 现有的 **Tools 区**配的是 `tools.dify_tools`（Dify 工具桥接，第一刀后端不做注入）；F-1 的 `allowed_tools` 是 **Claude Code 内置工具**白名单（Read/Bash 等），两者是不同字段、不同注入路径。UI 上需明确区分，避免编辑者以为 Tools 区就是工具闸。

**空配置兜底语义（PRD §7 待确认，本 TRD 建议）**：后端 `build_launch_options_config` 现为 `allowed_tools=list(sdk.allowed_tools) or None`，`None` → 容器回落全量 ALL_TOOLS。因此：
- **建议：空 = 全量**（当前后端行为），UI 默认全勾选，编辑者取消勾选来收窄。语义直观、不破坏现有裸运行 preview。
- 备选「空 = 最严（无工具）」更安全但会让未配置的老 agent 突然没工具，需灰度。**本 TRD 采「空=全量」**，与后端现状一致，不需改后端。

**落点**：新建 `orchestrate/advanced/tools-permission.tsx`（或 `sdk-tools.tsx`），挂进 `AgentAdvancedSettings`（advanced/index.tsx，`AgentEnvEditor` 之后）。放 Advanced 折叠区内——与 max_turns/effort「不显眼」的定位一致，`allowed_tools` 是安全向高级项。

**状态接线（三处必改）**：
1. `FormState` 加 `sdkAllowedTools?: string[]`（form-state.ts）。命名跟随现有 camelCase 习惯（`envVariables` 等）。
2. `defaultAgentSoulConfigFormState` 加默认值（`sdkAllowedTools: undefined` 或全量常量）。
3. `formStateToAgentSoulConfig` 加 `sdk` 分支：
   ```ts
   sdk: {
     ...baseConfig?.sdk,
     allowed_tools: formState.sdkAllowedTools ?? baseConfig?.sdk?.allowed_tools ?? [],
   },
   ```
   `agentSoulConfigToFormState` 反向读 `config?.sdk?.allowed_tools`。
   > **注意保留 baseConfig 其它 sdk 字段**（max_turns/effort/permission_mode）——只覆盖 allowed_tools，`...baseConfig?.sdk` 展开在前。这样后端注入的 max_turns/effort 默认值不被前端清空。

**内置工具清单来源（已落地）**：前端唯一分类入口为 [`web/features/agent-v2/agent-composer/builtin-tools.ts`](../../../../web/features/agent-v2/agent-composer/builtin-tools.ts)。它定义 visible / hidden / disabled / dependencies，文档只引用分类，不再复制容易过期的固定工具名单。后端对应策略仍需保持同步；生成体系修复前该同步关系由测试/审查保护。

### F-2 采样参数隐藏（决策 4）

**问题**：`model-config/field.tsx:56` 的 `ModelParameterModal` 暴露温度/top_p/penalty 等采样参数，但后端第一刀 `config_injection` **不注入** `model_settings` 的采样参数（决策 4：Claude Agent SDK 跑 Claude Code CLI，不透传经典采样参数）。现状 = 编辑者能调、但注入时丢弃 = **配了不生效**，误导。

**决策 4 要求**：「不注入，UI 直接隐藏」（不显示，不做"不生效"标注）。

**落点**：`model-config/field.tsx` 的 `ModelParameterModal` 触发按钮（均衡器）。方案：
- **移除**均衡器按钮 + Modal 挂载（最彻底，符合"直接隐藏"）。
- 或保留组件但只暴露真正生效的（决策 4：最多 `max_tokens`，待核实 SDK 落点）——但 max_tokens 后端第一刀也没注入，**本期建议整体移除采样参数入口**，`max_tokens` 待后端做了再加。

**注意**：`ModelParameterModal` 是共享组件（`model-provider-page`），只在 agent-v2 的 model-config 里移除引用，不动共享组件本身。`model_settings` 字段在 `AgentComposerModel` 上保留（不删类型，避免连锁），只是 UI 不再产生它——`currentModel.model_settings` 保持 `undefined`。

### F-3 开场白 / 建议问题入口归位（决策 20，评估项）

**现状**：`app_features.opening_statement / suggested_questions` 有入口，但在 `preview/chat-features-panel.tsx`（preview 聊天侧栏，preview header 触发），不在 orchestrate 配置列。

**决策 20**：开场白 + 建议问题保留，**纯前端渲染，不涉运行时注入**。

**评估**：这两项是"纯前端"（不注入容器），且已有可用入口（在 preview 侧）。**是否移入 orchestrate 配置列是产品/交互取舍，非功能缺失**：
- **不动**（建议）：现入口可用，preview 侧配"聊天体验"符合语境；移动是纯 UI 重排，收益低、回归面（chat-features-panel 现有测试）不小。
- **移入配置列**：若产品要求"所有 agent 配置集中在 configure 页"，则把 `chat-features-panel` 的开场白/建议问题部分抽成 orchestrate 配置区。

**本 TRD 建议 F-3 不做**（列为已知现状，非 gap），除非产品明确要集中化。**待 PRD §7 / 产品确认**。

### 修改清单

| 文件 | 变更 | 对应 |
|---|---|---|
| `agent-composer/form-state.ts` | `FormState` 加 `sdkAllowedTools?: string[]`；default 加默认 | F-1 |
| `agent-composer/conversions.ts` | `formStateToAgentSoulConfig` 加 `sdk` 分支（保留 baseConfig 其它 sdk 字段）；`agentSoulConfigToFormState` 反向读 | F-1 |
| `agent-composer/store-modules/`（新建 `sdk.ts` 或并入 tools.ts） | sdk allowed_tools 的 jotai atom + setter | F-1 |
| `orchestrate/advanced/tools-permission.tsx`（新建） | 内置工具白名单多选 UI；挂进 AgentAdvancedSettings | F-1 |
| `orchestrate/advanced/index.tsx` | 挂载新组件（AgentEnvEditor 之后） | F-1 |
| 内置工具常量（位置待定） | Claude Code 工具清单（对齐后端 ALL_TOOLS） | F-1 |
| `orchestrate/model-config/field.tsx` | 移除 `ModelParameterModal` 引用（采样参数入口） | F-2 |
| `web/i18n/en-US/agent-v-2.json` + 23 locale | 新增：工具白名单标题/工具名/说明等 key | F-1 i18n |
| `orchestrate/**/__tests__` | 新组件 spec + conversions sdk 分支断言 | 验收 |

> `chat-features-panel.tsx`（F-3）**默认不改**。

### 无新依赖

工具多选可复用 dify-ui 现有 checkbox/list primitive，不引新库。

## 状态流转（F-1）

```
后端 snapshot.sdk.allowed_tools
  → agentSoulConfigToFormState: config.sdk.allowed_tools → FormState.sdkAllowedTools
  → jotai atom → tools-permission.tsx 多选 UI（编辑者勾选）
  → formStateToAgentSoulConfig: FormState.sdkAllowedTools → AgentSoulConfig.sdk.allowed_tools
  → 保存 → snapshot → 后端 config_injection.build_launch_options_config
  → AGENT_RUNNER_LAUNCH_CONFIG(JSON) env → 容器 Runner build_options 的 allowed_tools
```

## 配置变更

- 无环境变量变更。i18n key 新增需同步 `web/i18n/en-US/` + 全 23 locale（`web/CLAUDE.md` 约束）。

## 验证方式

1. **Vitest/RTL**（沿用 `web/docs/test.md` + `frontend-testing` skill）：
   - `conversions.spec`：给定含 `sdk.allowed_tools` 的 AgentSoulConfig → formState 往返（round-trip）不丢字段；空 allowed_tools 的兜底；**保留 baseConfig 的 max_turns/effort**（断言 sdk 分支不清空其它字段）。
   - `tools-permission.spec`：勾选/取消 → atom 更新 → 保存产出正确 allowed_tools；默认全量（若采「空=全量」）。
   - model-config：断言采样参数入口已移除（`ModelParameterModal` 不再挂载）。
2. **tsc --noEmit** 零错误。
3. **真实浏览器**（起 dev）：Advanced 折叠区出现工具白名单；取消勾选 Bash → 保存 → preview 里 agent 调不出 Bash（配合后端注入，端到端验生效）；model-config 无采样参数按钮。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| **sdk 分支覆盖 baseConfig 其它 sdk 字段** | max_turns/effort 被清空，后端注入默认丢失 | `...baseConfig?.sdk` 展开在前，只覆盖 allowed_tools；测试断言保留 |
| 内置工具清单两端漂移 | 前端列的工具与后端 ALL_TOOLS 不一致 | 单一来源（contracts 生成或注释锁定后端常量）；测试对照 |
| 空 allowed_tools 语义（空=全量 vs 空=无） | 老 agent 突然无工具 | 采「空=全量」与后端现状一致；不改后端 |
| 移除采样参数入口破坏现有 model-config 测试 | 回归 | 同步改 model-config spec；`model_settings` 类型保留不删 |
| Tools 区 vs allowed_tools 混淆 | 编辑者误解工具闸 | UI 文案/位置区分：Tools=Dify 工具桥接（第一刀不注入）、白名单=Claude Code 内置工具 |
| i18n 23 locale 遗漏 | 缺 key 报错 | 全量同步 + 值非空校验 |

## 待核实项（实现前回查）

- 工具分类已以 `agent-composer/builtin-tools.ts` 为前端入口；后续若生成契约能承载该集合，再评估去除前后端手工同步。
- generated Agent `AgentSoulConfig` 已包含 `sdk`；后续只需核对并清理仍残留的本地影子类型。生成体系整体稳定性仍未解决。
- 空 allowed_tools 兜底语义最终产品确认（PRD §7-2）。
- F-3 开场白/建议问题是否要移入配置列（PRD §7 / 产品）。
- 采样参数移除后，`max_tokens`（决策 4 唯一可能生效项）是否本期就加——取决于后端是否注入（现未注入，建议缓做）。
- permission 菜单（决策 5）：明确本期不做，待后端去 bypass + HITL 通道（后端 TRD 设计三）落地后单独出文档。
