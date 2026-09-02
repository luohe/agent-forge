# Agent 内置工具白名单治理（SDK 内置工具口径统一 + 后端校验）

> 状态: 草稿 | 日期: 2026-09-01

## 关联文档

- 伞需求: [agent-tool-bridge](./agent-tool-bridge.md)（本需求为其拆分子需求之一）
- 需求来源: [agent-config-injection](./agent-config-injection.md)（第一刀只透传白名单字符串，未做治理）
- 相关需求: [agent-permission-hitl](./agent-permission-hitl.md)（运行时工具拦截/审批，与本需求的「配置期治理」互补）

---

## 一句话

把 Claude Agent SDK 的内置工具从「前端能勾、后端裸传」补齐为**前后端口径统一、后端可校验的白名单治理**：明确当前工具集（7 个）、危险工具标注一致、非法/危险工具在配置产生与注入链路有明确处理。

## 优先级

**P1**——伞需求 [agent-tool-bridge](./agent-tool-bridge.md) 的第一刀。前端已部分落地，主要补后端缺口，体量小、可独立先行，是桥接工作之外的低风险切片。

## 拆分背景

`agent-config-injection` 第一刀把 `AgentSoulConfig.sdk.allowed_tools` 原样透传（`config_injection.py:99-108`），未建立治理面。入池当天 commit `f58cb49e` 补了前端勾选 UI，但后端校验仍缺。本需求收敛为「治理」这一独立、低耦合的切片，与 Dify 工具桥接解耦推进。

## 背景（实证，路径相对仓库根）

### 前端已落地部分

- 勾选 UI：`web/features/agent-v2/agent-composer/orchestrate/advanced/tool-whitelist.tsx`，`Bash`/`Write` 有 `dangerous` 标注与危险提示。
- 工具集常量：`web/features/agent-v2/agent-composer/builtin-tools.ts` 定义 7 个——`Read`、`Write`、`Edit`、`Grep`、`Glob`、`Bash`、`WebSearch`。
- store 语义：`store-modules/sdk-tools.ts` 中 `sdkAllowedTools === undefined` 表示「无白名单→全集」；勾选回全集时归一化回 `undefined`，避免「全集」与「显式列全部」漂移。

### 后端缺口（本需求核心）

- `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:61` 的 `ALL_TOOLS` 同为 7 个，与前端一致但**两处各自硬编码，无单一事实源**。
- `config_injection.py:99-108`：`build_launch_options_config` 把 `allowed_tools` 透传，空列表→`None`→回退全集（同文件 :55-60 注释）。
- `adapter.py:110-113`：`allowed_tools` 直接 `",".join(...)` 拼进 `--allowedTools`，**无合法性/危险性校验**。非法工具名（拼写错误、不存在的工具）与危险工具（Bash/Write）都会静默透传到容器。

### 口径偏差需先修正

早期草稿称「22 个 SDK 内置工具」，源自 `docs/action/API文档/python.md` 的 SDK 全量能力清单，与本平台当前实际暴露的 7 个不一致。治理的第一步是确定口径：当前对齐 7 个，若未来放开更多工具再演进。

## 范围

### 做

- **统一工具集事实源**：前端 `builtin-tools.ts` 与后端 `ALL_TOOLS` 的 7 工具清单与危险标注对齐；评估以契约/共享定义消除「两处各自硬编码」。
- **后端校验链路**：在配置产生或注入链路（`config_injection.py` / `adapter.py` 一侧）对 `allowed_tools` 做校验——非法工具名有明确处理（拒绝或过滤 + 告警），危险工具的放行有可审计的记录点。
- **默认集与回退语义固化**：明确「未配置=全集」的语义在前后端一致，且此语义与危险工具默认是否包含的关系明确。

### 不做

- 运行时工具拦截 / `can_use_tool` 审批 / HITL → [agent-permission-hitl](./agent-permission-hitl.md)。本需求是**配置期治理**，不是运行期拦截。
- Dify 平台工具的白名单（那是桥接子需求的事）→ 本需求只治理 SDK 内置的 7 个。

## 退出条件

- 前端勾选的工具集与后端校验的工具集口径完全一致，非法工具名不会静默透传到容器。
- 后端对 `allowed_tools` 有明确校验：非法值被拒绝或过滤，危险工具放行有记录。
- 「未配置=全集」回退语义在前后端一致且有测试覆盖。

## 待澄清问题（进入 PRD 前）

1. 白名单是「agent 级」单层，还是「租户级默认 + agent 级覆盖」两层？（来自伞需求）
2. 工具集口径固定在 7 个，还是预留演进到 SDK 更大集合的扩展点？（来自伞需求）
3. 非法工具名的处理策略：配置保存时拒绝（前端拦截 + 后端兜底）还是注入时静默过滤？
4. 危险工具（Bash/Write）是否需要「配置期显式确认」这一步，还是仅靠运行期 HITL 兜底（若后者则本需求只做记录点，不做确认 UI）？
