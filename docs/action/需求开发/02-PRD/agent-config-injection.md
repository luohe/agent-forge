# Agent 配置注入（第一刀） — PRD

> 状态: 已完成 | 日期: 2026-09-01
>
> 交付范围：C-1~C-3 / I-1 / I-3 / I-4 / I-5 / I-8 / E-1 / M-1 曾按第一刀实现并测试（分支 `feat/agent-config-injection`）；其中 C-2/C-3 的 Provider 凭据/endpoint 注入容器现已被 [Agent Node 内嵌模型代理](../01-需求池/agent-model-gateway.md) 取代，目标态是容器零 Provider secret。独立 HITL/permission（含 AskUserQuestion / ExitPlanMode 解禁）与 Publish/role-aware resolver 明确不属于第一刀。

> **范围说明**：本 PRD 只覆盖决策记录定的**第一刀边界**（让 preview 从"裸 Claude Code 运行时"变成"真正按 `AgentSoulConfig` 运行的 agent"，作为删旧全局 Worker 链的前置）。24 项配置的完整取舍见[决策记录](../10-决策记录/agent-config-injection-decisions.md)；标注"独立后续工程 / 对外开放前必做 / 明确不做"的项不在本期。

## 关联文档

- 需求来源: [agent-config-injection](../01-需求池/agent-config-injection.md)
- 决策记录（24 项逐项取舍 + 两条架构判断 + 消息链路缺口）: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- 后端 TRD: [agent-config-injection-backend](../03-TRD/agent-config-injection-backend.md)
- 前端 TRD: [agent-config-injection-frontend](../03-TRD/agent-config-injection-frontend.md)
- 总体规划（第二期可用性）: [roadmap](../00-总体规划/roadmap.md)
- 相关需求（L3 文件能力，本期只做"编辑器 + 管理"能力壳，配置项归此）: [agent-workspace-files](../01-需求池/agent-workspace-files.md)
- 相关需求（会话持久化，共用容器/目录边界的下一站）: [agent-preview-session-resume](../01-需求池/agent-preview-session-resume.md)
- 相关背景（新容器运行时链路）: [claude-agent-sdk-client-migration-app-runtime-decisions](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)

---

## 1. 目标与背景

### 背景（代码查实基线，2026-08-31）

平台正从"旧全局 Worker 链"迁到"每 App 一容器的新运行时链"。**旧链**（`api/core/agent_sdk/worker.py` → `SdkExecutionConfig` → `adapter.py` 本地 `claude` CLI 参数）是**目前唯一真正按 Agent 配置运行的链**：它读 `active_config_snapshot_id` 指向的 snapshot，把 model / system_prompt / permission_mode / allowed_tools / max_turns / effort / 凭证全部注入。

但线上 preview 走的是**新容器链**（Console API → Node Agent → 容器内 Runner），这条链**几乎不读 Agent 配置**：

- 容器启动参数 `RuntimeLaunchRequest` 只带 `model`，其余全缺（`claude_agent_sdk_runtime.py`）。
- 权限、工具在 `build_options` 里**硬编码**：`permission_mode="bypassPermissions"`、`allowed_tools=ALL_TOOLS`——与配置模型 `AgentSoulSdkConfig`（其 `permission_mode` 闭集刻意排除 bypass）方向相反。
- 模型名 / API key / endpoint 全部来自**节点级 host 环境变量**（`agent_node.py` 的 `_provider_env`，节点启动时冻死、tenant-agnostic），不是按租户/App 解析。能按租户解析真凭证的 `get_anthropic_runtime_credentials` 只被旧链调用，新链从没调过。
- provision 全链路（`create_agent_app_instance_task` → `create_instance` → node `ensure`）**没有任何一步读 Agent 的 snapshot**。

**结论**：删旧链之前，必须先在新容器链重建配置注入能力，否则删完就是"所有 agent 跑同一套 node 级固定配置、无视租户在页面上配的一切"。这就是本需求的定位——**删旧链的硬前置地基**。

### 目标（一句话）

让编辑者在 preview 里配置的 Agent 身份与第一刀运行参数（人设、模型选择、工具选择、max_turns、effort、普通明文 env）穿过 `ensure` 并生效。Provider 凭据与真实 endpoint 不再进入容器，而由 Node 内嵌模型代理按 snapshot 的显式 `credential_ref` 解析。非 bypass permission、危险工具审批、AskUserQuestion / ExitPlanMode 与 Publish 是独立需求。

### 两个必须先说清的安全洞（本需求要堵的）

1. **权限硬编码 bypass**：`build_options` 恒 `bypassPermissions` + 恒全量工具，编辑者收窄不了，且 bypass + Bash 可读容器内一切。
2. **节点级共享 key**：一个节点上所有租户的容器共用一把 host env 里的 Anthropic key，bypass + Bash 可 `echo` 出来——**整租户/平台级爆炸半径**。

---

## 2. 用户故事

- **US-1（人设）**：作为编辑者，我希望 Agent 用我写的系统提示词运行，且保留 Claude Code 的工具使用底座，这样它是"会用工具的专家"，而不是被替换成纯角色对话体。
- **US-2（模型 + 凭证）**：作为编辑者，我希望 Agent 用我在"模型供应商"页为本租户配的模型名、API key、自定义 endpoint 运行，而不是全平台一把共享 key、一个固定模型。
- **US-3（权限菜单）**：作为编辑者，我希望我能决定 Agent 允许哪些权限模式（含是否放开 bypass），preview 里能以非 bypass 模式测试"危险工具要不要审批"。
- **US-4（工具白名单）**：作为编辑者，我希望我能选 Agent 能用哪些工具（如问答 agent 只给 Read/Grep），这是比权限更硬的安全闸。
- **US-5（审批 HITL）**：作为编辑者，当 Agent 在非 bypass 下要用危险工具时，我希望前端弹出审批请求让我批准/拒绝，而不是会话卡死。
- **US-6（问用户）**：作为编辑者，当 Agent 调用 AskUserQuestion / ExitPlanMode 问我问题时，我希望能看到问题并作答，而不是它默默流过、我无从回应。
- **US-7（工具实时可见）**：作为编辑者，当 Agent 在跑 Bash/Read 时，我希望实时看到它在调什么工具，而不是界面空白像卡住。
- **US-8（限流可见）**：作为编辑者，当被模型限流时，我希望界面有明确提示，而不是无声等待。
- **US-9（env 变量）**：作为编辑者，我希望我声明的明文环境变量能注入 Agent 容器，供其内部工具/脚本读取。
- **US-10（发布数据接线）**：作为编辑者，我点"发布"后，希望系统冻结当前配置为一个版本快照并标记为已发布版本，为将来"发布版对外服务"打底（本期只做数据层动作，不做双实例）。

## 3. 功能范围与验收标准

> 分层沿用决策记录：**L1 核心身份** / **L2 能力与安全** / **消息链路** / **零散** / **发布数据层**。每项标注对应决策号。

### 3.1 P0 — 第一刀必做

> **范围调整（2026-09-01）**：经实现后核对，下列 P0 项已从本期拆为独立需求，本 PRD 表格保留作历史记录：
> - **I-2 权限菜单 + M-3 HITL 双向通道 + M-2 限流透出** → [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)（permission 与 HITL 强绑定，须同批交付）。
> - **E-3 发布数据层 + C-4 provider 校验** → [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md)。
>
> 本期实际交付：C-1~C-3 模型接线、I-1/I-3/I-4/I-5 结构化注入、I-8 采样参数隐藏（前端）、E-1 env.variables、M-1 工具实时渲染（已在线上）。I-6/I-7 见表内说明。

#### A. 模型配置接线（决策 3-管道 / 3a）—— 硬前置，一切的地基

| 编号 | 功能 | 验收标准 |
|---|---|---|
| C-1 | 模型选择按 Agent 配置生效 | snapshot 保存实际模型；容器只得到代理逻辑模型名，Node 在每次请求按当前 snapshot 覆盖真实 model；同节点不同 Agent 可使用不同模型 |
| C-2 | 凭据按租户解析 | **现目标态**：不注入容器。Node 按物理实例身份、tenant 与显式 `credential_ref` 精确解析；禁用节点级共享 key，secret 不落 snapshot/log/git/env |
| C-3 | 自定义 endpoint | **现目标态**：不透传到容器。Node 从目标 credential 读取并校验 `anthropic_api_url`，作为 LiteLLM SDK 上游参数 |
| C-4 | 模型 provider 校验 | P0 只允许官方 Anthropic canonical provider；保存、发布和运行均 fail closed，Codex/其他 Provider 后移 |

> **本会话已改动、需在 TRD 反映的现状**：`agent_runner.py` 已加 `ANTHROPIC_MODEL` 作为 model 兜底来源；`container_manager.ensure` 已加"缓存 ref 校验 + stale 重建"，但**重建仍不重注 per-App 配置**——C-1~C-3 需把 per-App 配置真正参数化进 `ensure` 链，不能只靠这两处兜底。

#### B. L1/L2 结构化注入（通道 A：改 `build_options` / `RuntimeLaunchRequest`）

| 编号 | 功能 | 决策 | 验收标准 |
|---|---|---|---|
| I-1 | 系统提示词追加式 | 1 | Agent 系统提示词 = Claude Code preset **追加** Agent 人设（非替换）；旧链的替换式行为不复现；按 SDK 0.2.152 追加式字段落地 |
| I-2 | 权限菜单机制 | 5 | `build_options` 不再硬编码 bypass；权限来自配置；编辑者可在 preview 定义 publish 下终端用户可选的 permission 集（含 bypass）；preview 下编辑者可直接用任意模式 |
| I-3 | 工具选择接线（历史字段名 `allowed_tools`） | 6 | 第一刀按配置收窄最终工具集合；工具分类引用 `web/features/agent-v2/agent-composer/builtin-tools.ts`，不在文档复制固定清单。当前 runtime 仍将该集合同时传给 `tools`（模型可见集合）与 `allowed_tools`（自动批准子集）并固定 bypass；正确拆分及 `disallowed_tools`/`can_use_tool` 归独立 HITL/permission 需求 |
| I-4 | max_turns 失控保护 | 8 | 注入配置值（默认 200），替掉"用 SDK 默认"；不在 UI 暴露 |
| I-5 | effort | 9 | 注入配置值（默认 high），SDK 0.2.152 已确认支持 `--effort`；不在 UI 暴露 |
| I-6 | disallowed_tools 兜底 | 7 | 不作为编辑者配置项；仅平台内部兜底（若 SDK 有隐式默认工具，核实关闭） |
| I-7 | max_budget_tokens | 10 | 保持 None（不设单次硬顶）；成本靠 max_turns 兜底 |
| I-8 | model_settings 采样参数 | 4 | 只注能生效的（最多 max_tokens，待核 SDK 落点）；温度/top_p 等采样参数不注入，UI 隐藏（前端项） |

#### C. 消息链路缺口（模型消息如何到前端 + 反向交互）

| 编号 | 功能 | 决策 | 验收标准 |
|---|---|---|---|
| M-1 | 工具调用实时渲染 | 消息链路 | `agent_thought` 数据已在线上，前端 reducer/hook 接上实时渲染；Agent 调 Bash/Read 时前端实时显示，不再空白 |
| M-2 | 限流等系统消息透出 | 消息链路 | SystemMessage/RateLimitEvent 不再在 Layer 1 静默丢弃；被限流时前端有提示 |
| M-3 | **HITL 双向通道**（最重，架构级） | 消息链路 ★ | 见 §3.2 单列 |

#### D. 零散 + 发布数据层

| 编号 | 功能 | 决策 | 验收标准 |
|---|---|---|---|
| E-1 | env.variables 注入 | 15 | 编辑者声明的明文环境变量经通道 C 注入容器 env；补齐新容器链的 env 注入通道（现"有接口没人用"） |
| E-2 | 开场白 + 建议问题 | 20 | 保留，纯前端渲染，不涉运行时注入（前端项） |
| E-3 | 发布数据层接线 | 判断三 | 点发布：`DRAFT` → 建 `AgentConfigSnapshot` → `active_config_snapshot_id` 指过去 → **首次真正把 `active_config_is_published` 置 True**；**不做双实例**（走路径甲，edit/published 共用容器，只在"读哪份配置"分叉） |

### 3.2 HITL 双向通道（M-3，历史需求项；已拆出，不属于第一刀）

**当前准确语义**：`tools` 是模型可见集合，`allowed_tools` 是自动批准子集，`disallowed_tools` 明确禁止；只有权限判定仍需交互时 SDK 才调用 `can_use_tool`。SDK 0.2.140 起 string prompt 已可与 `can_use_tool` 共用控制通道，但这只是 SDK 前置能力，不代表 AgentForge 产品 HITL 已实现。当前 runtime 把同一最终集合同时传给 `tools`/`allowed_tools`，固定 `bypassPermissions` 且未传回调，所以不存在真实审批点。AskUserQuestion / ExitPlanMode 当前还被工具策略过滤，不是“已经作为普通 tool_use 流到前端”。本节只保留历史需求索引，具体设计与验收以 [agent-permission-hitl](../01-需求池/agent-permission-hitl.md) 为准；实现前必须对锁定的本地 0.2.152 wheel 做 Probe。

| 编号 | 功能 | 验收标准 |
|---|---|---|
| H-1 | runtime 开审批回调 | `build_options` 去 bypass、传 `can_use_tool` 回调，接权限菜单（I-2） |
| H-2 | 消息类型 + SSE 事件扩展 | 中性 union 新增消息类型（如 `permission_request` / `question`）+ 对应 SSE 事件；线上事件词表从 5 个扩展 |
| H-3 | 回答端点 | Runner/Node 新增回答端点（如 `POST /sessions/{id}/permissions/{request_id}`），把回答路由回挂起的控制请求 |
| H-4 | SessionActor 第三种命令 | writer 接"回答"命令，解开在途 `can_use_tool`，而非只起新 run |
| H-5 | 审批 / 问题 UI | 前端审批 UI + AskUserQuestion 问题选项 UI（前端项，配合 H-1~H-4） |

**验收总口径**：preview 在**非 bypass** 模式下，Agent 调危险工具 → 前端弹审批 → 编辑者批准/拒绝 → 会话继续，不卡死；Agent 调 AskUserQuestion → 前端显示选项 → 作答 → 会话继续。

## 4. 非目标（本期明确不做，各有归属）

沿用决策记录的边界，逐条给出**为什么不做 + 归到哪**：

| 不做项 | 决策 | 归属 |
|---|---|---|
| L3 文件真源与文件编辑器（技能/`.mcp.json`/CLAUDE.md/附件） | 11/14/17 判断二 | 路线二文件能力，归 [agent-workspace-files](../01-需求池/agent-workspace-files.md)；本期容器 `.claude/` 本就空，不隔离 L3 = L3 先整体不做，天然对齐路径甲 |
| Dify 内部工具/插件桥接（MCP 桥回 Dify 工具系统） | 12 | 平台核心能力，独立后续工程（凭证解析在容器外、租户边界、runtime_parameters 一整块子系统） |
| RAG 知识库检索工具 | 18 | 归 12 批次，形态=知识库包装成检索工具/MCP |
| cli_tools 自动安装管线 | 13 | 独立后续；内部阶段编辑者手动装 |
| env.secret_refs 密钥 | 16 | 独立后续；存储方式（明文/加密引用）留待独立设计 |
| **双实例**（edit / published 分容器） | 判断三 | L3 上线时的目标形态；本期路径甲共用容器。**留 0 实现钩子**：请求带 `role` 语义、发布分叉写在一个清晰解析点 |
| 平台托管 + 额度扣减（含 usage 可信回传） | 3b | 对外开放前必做；与第二期 session 持久化的用量/配额合并 |
| 跨用户隔离、网络出口 egress 硬强制、目录快照 | 安全三条 | 对外开放前必做（内部可信阶段按爆炸半径分层，单容器半径推后） |
| thinking 透出 | 消息链路 | 一期暂不做（用户明确）；与 effort=high 的矛盾记账 |
| sandbox、语音/内容审核、app_variables、human.*、misc_legacy | 22/20/21/19/23 | 明确不做（与固定容器模型冲突 / 非 Claude 原生概念） |

## 5. 依赖与前提

- 依赖新容器运行时链已落地（Console API → Node Agent → 容器 Runner，见 client-migration 决策）。
- 当前 Save 会创建 immutable `AgentConfigSnapshot` 并更新 `active_config_snapshot_id`，因此 Preview 当前读 active snapshot；目标态“Preview live draft / Published frozen snapshot”尚未实现，也尚无 role-aware resolver，归 [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md)。
- 依赖 `get_anthropic_runtime_credentials`（`credentials.py`）已能按 tenant+model 解析真凭证（现只服务旧链，本期接进新链）。
- **前提铁律**：删旧全局 Worker 链**必须在本需求的 C/B/H 落地并验证之后**——顺序不能反，否则出现"配置无处注入"的空窗。
- SDK 锁定 0.2.152。第一刀已落地的追加式 system prompt 以当前实现测试为准；独立 HITL 开工前必须对本地 wheel Probe `can_use_tool`、permission result、AskUserQuestion / ExitPlanMode 与会话热切行为，不能仅据文档推断。

## 6. 验收方式

- **后端单测**（从仓库根 `uv run --project api pytest`；integration 默认 CI-only）：配置解析 → `ensure` 参数化 → `build_options` 产出断言（含 permission/tools/prompt 来自配置而非硬编码）；HITL 通道的命令路由与在途请求解挂起。
- **真实浏览器 E2E**：preview 里配不同模型/权限/工具 → 触发运行 → 核对生效；非 bypass 下触发危险工具 → 审批流；AskUserQuestion → 作答流；限流提示；工具实时渲染。
- **多租户边界核对**：两个租户各自的 key/endpoint 不串；bypass + Bash 读不到别租户凭证（节点级共享 key 已禁用）。用 `/tenant-boundary-review`、`/agent-runtime-security`。
- `dev/reformat`、`dev/ty-check`（或 `dev/pyrefly-check-local api/core/agent_sdk`）。

## 7. 已定决策（收敛于决策记录）

24 项逐项取舍、两条架构判断（一条运行链 + 配置解析层；路径甲两态 Preview/Publish）、消息链路四缺口与 HITL 强绑定顺序，全部已在 [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md) 拍板。本 PRD 不重复推导，只把第一刀边界翻译成产品验收口径。技术落点见[后端 TRD](../03-TRD/agent-config-injection-backend.md)。

**遗留待产品确认（实现前）**：

1. 权限菜单（I-2）在 preview 的 UI 形态：编辑者"定义可选集"与"当前测试用哪档"如何在同一面板表达。
2. 工具白名单（I-3）空配置的兜底语义：空 = 全量 ALL_TOOLS，还是空 = 无工具（最严）。倾向后者（安全默认），待确认。
3. 发布（E-3）在无双实例下，preview 与 published 读不同配置但共用容器/transcript 的可感知边界（编辑调试与"发布版行为"混在一个容器，第一刀内部可忍，需产品知情）。
