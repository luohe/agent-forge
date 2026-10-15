# Agent 完整配置接入运行时（总伞需求：AgentSoulConfig → Claude Agent SDK 全量落地）

> 状态: 已完成 | 日期: 2026-10-14 | 口径: 总伞关单。未完成子项单独跟进：内置工具白名单治理、密钥库、cli_tools 自动安装。model.model_settings 未单独立项

## 关联文档

- 独立 roadmap（分阶段规划，本需求主视图）: [agent-config-runtime-roadmap](../00-总体规划/agent-config-runtime-roadmap.md)
- 总体规划: [roadmap](../00-总体规划/roadmap.md)
- 前置基线（第一刀，已收尾）: [agent-config-injection](./agent-config-injection.md) — 只接入了 5 项(system_prompt / allowed_tools / max_turns / effort / model)
- 前置决策（24 项逐项取舍）: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- **下辖分支伞 / 子需求（已存在，本总伞统领而非重定义）**：
  - [agent-tool-bridge](./agent-tool-bridge.md) — 工具接入(中层伞:内置治理 + MCP + native 桥接)，接 `tools` 字段
  - [agent-rag-retrieval-tool](./agent-rag-retrieval-tool.md) — 知识库 → 检索工具，接 `knowledge.sets`
  - [agent-permission-hitl](./agent-permission-hitl.md) — permission_mode + HITL 双向通道，接 `permission`/`human`（P0，架构级）
  - [agent-secret-store](./agent-secret-store.md) — 接 `env.secret_refs`
  - [agent-cli-tools-provisioning](./agent-cli-tools-provisioning.md) — 接 `tools.cli_tools`
- **相邻但不在本伞下（引用，勿当子需求）**：
  - [agent-workspace-files](./agent-workspace-files.md) — 管 workspace 工作目录文件 CRUD（母需求 edit-publish-frontend），非 `.claude` 配置目录
  - [agent-publish-data-layer](./agent-publish-data-layer.md) — 属发布线，仅 C-4 provider 配置期校验沾边

---

## 一句话

让编辑者在配置页设置的**整个 Agent 身份**（`AgentSoulConfig` 的全部字段：模型采样参数、权限模式、工具治理、知识、MCP、HITL、记忆、文件、密钥等），**真正穿过 ensure 注入容器内 Claude Agent SDK 运行时并生效**——把"配置模型设计面 ≫ 实现接入面"的缺口系统性补齐。

## 优先级

**P1（分阶段，跨多期）**——第一刀 `agent-config-injection` 已把最小可用链路（人设+工具白名单+轮次+努力度+模型+凭证）打通并删旧链前置就绪；本总伞承接其后**所有"定义了但未接入"的配置面**，工作量大，须分阶段、按子需求推进。

## 本文档的角色

本文档是**总伞需求（最高层主题聚合入口）**，只负责:界定"完整配置接入"的总范围、盘点接入现状与缺口、把工作按配置领域编排到已有的分支伞/子需求。具体用户故事、验收、技术路线落到各子需求的 PRD/TRD；分阶段计划落到独立 [roadmap](../00-总体规划/agent-config-runtime-roadmap.md)。

### 与已有伞的层级关系

```
agent-config-runtime（本总伞：完整配置接入）
├── agent-config-injection（第一刀，已收尾）—— 5 项最小链路
├── agent-permission-hitl（permission_mode + human，P0 架构级，宜最前）
├── agent-tool-bridge（中层伞：tools 字段接入）
│   ├── agent-builtin-tool-governance（可独立先行）
│   ├── agent-tool-bridge-mcp（桥接框架地基）
│   └── agent-tool-bridge-native（依赖 mcp 先定框架）
├── agent-rag-retrieval-tool（knowledge.sets，形态依赖 mcp 框架）
├── agent-secret-store（env.secret_refs）
├── agent-cli-tools-provisioning（cli_tools，授权边界依赖 permission-hitl）
└── (本伞新立) model.model_settings + sdk.disallowed_tools 小缺口

相邻线（引用，非本伞子需求）：
  agent-workspace-files（工作目录文件 UI，母需求 edit-publish-frontend）
  agent-publish-data-layer（发布线）
```

本总伞**不重定义**上述子需求，只提供总视图 + 缺口盘点 + 阶段编排。新增的、尚无归属的缺口（`model.model_settings`、`sdk.disallowed_tools`）在本伞下直接立项或并入最相近的子需求。

## 接入现状与缺口（2026-09-05 代码核实）

运行时只有两个函数读 `AgentSoulConfig`——`build_runtime_env` 与 `build_launch_options_config`（[config_injection.py:90-124](../../../../api/core/agent_sdk/config_injection.py)），最终构造 `ClaudeAgentOptions`（[claude_agent_sdk_runtime.py:94-114](../../../../api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py)）。

**① 已接入 SDK（5 项，第一刀交付）**：`prompt.system_prompt`、`sdk.allowed_tools`、`sdk.max_turns`、`sdk.effort`、`model.model`。

**② 仅进容器 env、未进 SDK options**：`env.variables`（逐条注入，保留名除外）；`model` 的 provider/plugin_id/credential_ref（仅用于凭证解析 → `ANTHROPIC_*` env）。

**③ 定义了但未接入（本总伞缺口）**：

| 缺口字段/域 | 现状 | 归属子需求 |
|---|---|---|
| `model.model_settings`（temperature/top_p/max_tokens/stop 等） | 一个采样参数都没进 | 待立项（本伞新增） |
| `sdk.disallowed_tools` | `build_options` 无此字段 → 丢失 | agent-builtin-tool-governance（对齐） |
| `sdk.permission_mode` | SDK 侧硬编码 bypassPermissions | agent-permission-hitl |
| `sdk.max_budget_tokens` | 全链路无读取（决策 10 有意保持 None） | 视配额治理需要 |
| `tools`（MCP / Dify 工具桥接 / cli_tools） | agent_sdk 全目录零接入 | agent-tool-bridge(+子) / agent-cli-tools-provisioning |
| `knowledge.sets`（RAG） | 未接入 | agent-rag-retrieval-tool |
| `env.secret_refs` | 仅 variables 接了，secret 未做 | agent-secret-store |
| `config_skills` / `config_files` / `files` / `config_note` | 未接入（路线二：容器活文件） | 待定（文件 CRUD 由相邻 agent-workspace-files 提供能力壳，配置目录接入待归属） |
| `memory`（scope/budget/artifacts） | 未接入，尚未进需求池 | 待立项（roadmap 远期） |
| `human.*`（HITL 联系人/工具） | 决策 19 不做，走审批线 | agent-permission-hitl |
| `sandbox` / `app_variables` / `app_features` / `misc_legacy` | 决策 22/21/20/23 明确不做或仅前端 | — |

> 上述现状盘点的完整逐字段版本 + 证据见独立 roadmap 附录。**文档不等同于代码事实**，引用前回查 file:line。

## 总伞级退出条件

- 各分支伞/子需求的 PRD/TRD 均已建立并收敛边界。
- ③ 类缺口中标"做"的字段，均有明确归属（已有子需求或本伞新立项），无悬空缺口。
- 配置注入的能力面与 `AgentSoulConfig` 的设计面对齐（除决策明确"不做"项外），且 SDK 侧不再有"配了不生效"的静默丢弃。
- 多租户边界在每类新接入的配置上都被验证（凭证/工具/知识/密钥不串租户）。

## 待澄清（进入 roadmap 阶段划分时对齐）

- `model_settings` 与 `disallowed_tools` 这两个"低成本、无归属"的缺口，是本伞下新立独立小需求，还是并入最近的子需求（governance / 新建 model-settings 需求）？
- 阶段划分按"配置领域"（模型参数 / 工具 / 知识 / 安全 / 文件）还是按"用户可感知优先级"？
- 本总伞与 `agent-tool-bridge` 是"总伞含分支伞"还是平级并列 —— 需求方对聚合粒度的偏好。
