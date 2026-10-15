# Agent Dify 工具桥接 PRD

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- 需求来源（伞）: [agent-tool-bridge](../01-需求池/agent-tool-bridge.md)
- 需求来源（子）: [agent-tool-bridge-mcp](../01-需求池/agent-tool-bridge-mcp.md)、[agent-tool-bridge-native](../01-需求池/agent-tool-bridge-native.md)
- 总体路线: [AgentForge 开发路线图](../00-总体规划/roadmap.md)（第二期之后 · 能力分区扩展）
- 复用基础 PRD: [Agent 第二期配置注入](./agent-config-injection.md)（`dify_tools` 配置沿其链路下发）
- 关键决策: [Dify 工具桥接 — 通道选型与接入决策](../10-决策记录/agent-tool-bridge-decisions.md)
- 权限与 HITL: [agent-permission-hitl](./agent-permission-hitl.md)
- TRD: [Agent Dify 工具桥接 — 后端](../03-TRD/agent-tool-bridge-backend.md)

---

## 1. 背景

`agent-tool-bridge` 伞需求按技术分界拆成两刀：MCP 工具走 SDK 原生 `mcp_servers`，内置/自定义API/插件三类走「进程内适配 + 回调后端」。两个子需求已合并推进，范围统一为「**全部 provider 类型（builtin/api/plugin/mcp）**」——这是 [通道选型 ADR](../10-决策记录/agent-tool-bridge-decisions.md) 决策 3 的结论。

桥的不只是「让容器里 Claude 能喊到 Dify 工具」，而是让工具调用**回到 Dify 后端进程内、按租户实时解析凭证执行**。容器/SDK 侧不承担最终鉴权——A 租户容器不可解析到 B 租户凭证。这是本需求与「往容器塞一堆 MCP 配置」的本质区别。

第二期配置注入已经把 `AgentSoulConfig.tools.dify_tools`（`list[AgentSoulDifyToolConfig]`）落成了持久化配置字段，但**下游链路完全没接**：`config_injection.build_launch_options_config` 只读 `prompt` / `sdk.allowed_tools` / `sdk.max_turns` / `sdk.effort` / `sdk.permission_mode`，`tools.dify_tools` 至今无任何消费者。CLAUDE.md「文档不等同于代码事实」下核实：`config.tools.dify_tools` 在 `api/core/agent_sdk/` 全目录零引用。本需求把这个已存在的配置字段真正接到运行时。

## 2. 目标

提供一条「**选中的 Dify 工具 → 容器内 Claude 可调用工具**」的桥接通道，使：

1. 用户在一份 Agent 配置里选中哪些 Dify 工具可用（`tools.dify_tools`），这些工具在运行时以 `mcp__dify_tools__<tool_name>` 形态进入容器 SDK；
2. 工具被 Claude 调用时，回调在 Dify 后端进程内执行 `ToolManager.get_agent_tool_runtime(tenant_id, app_id, entity)` → `Tool.invoke(...)`，凭证按 `tenant_id + credential_ref.id` 实时解密；
3. 全部四类 provider（builtin/api/plugin/mcp）统一走 `get_agent_tool_runtime` 一条路径，桥接层不做类型分支；
4. 工具调用**直接执行**（auto-approve），不进 HITL 人工审批；
5. `strict_mcp_config=True`，容器只使用本 session 注入的 MCP server，读不到宿主/用户/插件 MCP 配置。

本需求不交付工具级 HITL 审批 UI（见 §5.3），不交付 MCP 工具作为外部网关的路线（ADR 决策 1 已否决）。

## 3. 用户故事

- 作为 Agent 配置者，我在 Agent 配置里选了「雅虎财经」这个 Dify 内置工具，运行 Published Session 时 Claude 就能调它拿数据，我不需要再手动配一遍 MCP server。
- 作为 Agent 配置者，我选了某租户下已配置凭证的插件工具，Claude 调用时凭证是**我租户的**，换到别的租户跑同一份配置会解析出**那个租户自己的**凭证（如果那个租户配了）。
- 作为平台管理员，我可以确认 Dify 工具调用不进 HITL——它们是 auto-approve 白名单，副作用工具无运行时人工拦断（安全边界落在凭证解析层，不是交互层）。
- 作为平台管理员，我可以确认容器读不到宿主 MCP 配置（`strict_mcp_config=True`），多租户下 A 租户容器不能触到 B 租户或宿主的 MCP。

## 4. 触发模型与边界

### 4.1 桥接的分层归宿（已实证）

**实证结论**：`build_options` 与 `@tool` 回调运行在**容器内**（`api/entrypoints/agent_runner.py` 明确「This module never imports claude_agent_sdk directly；SDK 藏在 Task 5 adapter 后」），而 `ToolManager.get_agent_tool_runtime` 需要 `tenant_id` + DB + 密钥绑定 tenant 的 AES 解密，只能运行在有 DB 直连与 tenant 反查来源的进程。容器只有 `app_id`（`AGENT_RUNTIME_APP_ID` env）与 role/instance，**没有 `tenant_id`、没有 DB、没有 Flask session**。

**原 Dify 工具执行层（实证锚点）**：原 Dify 的工具执行统一发生在 **Console API Flask 后端**（`ToolEngine`，`core/tools/tool_engine.py`，`agent_invoke`/`generic_invoke` 直接要求 request-scoped `session` + `user_id` + `message`），`get_agent_tool_runtime` 现有调用者也全在 Console（`current_user.current_tenant_id`）。但 AgentForge 目标形态的容器/Node 都不持 Console 登录态。**本桥接把执行点落在 Node**：Node 已有直连 PG 先例（`_attach_heartbeat` 建 `create_engine`+`configure_session_factory`、`model_proxy` resolver 用 `SessionFactory.create_session`），落地用窄 refactor 让 `get_agent_tool_runtime` 的凭证重建脱离 Flask `db.session` 改用 `SessionFactory.create_session`，`tenant_id` 从 `app_id → apps.tenant_id` 可信反查，不新增 Console 跳点与 `current_user` 登录态鉴权。

因此本桥接把它要接的东西分成三段，各归其位：

- **配置描述段（side-effect-free，进容器）**：`AgentSoulDifyToolConfig` 本身**不含凭证 secret**——`credential_ref` 只是个 id 引用（`type` + `id` + `provider`）。它经 `config_injection` 转成 `LaunchOptionsConfig` 的纯结构化字段，随 `AGENT_RUNNER_LAUNCH_CONFIG` JSON 进容器。
- **`@tool` 回调（容器内，SDK 唯一 import 点）**：容器里的 `claude_agent_sdk_runtime.build_options` 用 `@tool` + `create_sdk_mcp_server("dify_tools", ...)` 暴露 `mcp__dify_tools__<name>`；回调**不执行 Dify 工具**，而是把 `tenant_id` + 工具描述符 + 调用参数**回传给 Node 后端**。
- **凭证/DB 解析段（Node 后端进程内）**：Node 后端已有 `container → Node` 的既有内部通道（`NodeCompletionReporter` → `/nodes/apps/{app_id}/roles/{role}/internal/completions`，Bearer 鉴权）。本需求在**同一内部通道**上新增一个「工具执行」端点：Node 侧以 `tenant_id` + `credential_ref.id` 实时经 `get_agent_tool_runtime` 解密并执行 `Tool.invoke`，返回结果给容器回调。

> **关键修正**：ADR「每次回调触发时以 tenant_id + credential_ref.id 实时解密」的字面落地位置是 **Node 后端内部端点**，不是容器内 `@tool` 回调。容器回调只做「转发调用 + 组装 SDK 返回契约」，最终鉴权与凭证解析留在 Node 侧——这同时守住了多租户边界（容器无 tenant/无凭证）与「能力层用 MCP」的目标形态。此修正将与 ADR 同步（见相关决策一节）。

### 4.2 工具命名与展开

- 单个工具：`mcp__dify_tools__<tool_name>`（SDK 的 `mcp__<server>__<tool>` 约定，server 名固定 `dify_tools`）。
- `tool_name=None` 的 provider 级条目（`AgentSoulDifyToolConfig.tool_name` 为 `None`），在运行时展开为该 provider 当前声明的全部工具，`credential_ref` 对全部生效（见 [配置实体注释](../../../api/models/agent_config_entities.py) 的 `[§tool:<provider>/*§]` 形态）。

### 4.3 回调返回值契约

`@tool` 回调返回 `{"content": [{"type": "text", "text": ...}]}`。Dify `Tool.invoke` 产出 `Generator[ToolInvokeMessage]`，回调内消费后：

- `TextMessage` / `JsonMessage` → 拼进 `text`（JSON 用 `json.dumps`）。
- `BlobMessage` / `BlobChunkMessage` / `FileMessage` / `VariableMessage` → 以 marker/说明文本降级，不塞二进制进 SDK（BLOB/FILE 行承接见 [agent-workspace-files](../01-需求池/agent-workspace-files.md)）。

### 4.4 凭证与多租户边界

- 凭证不进容器 env：每次回调触发时以 `tenant_id` + `credential_ref.id` 实时经 `create_provider_encrypter`（AES，密钥绑定 tenant）解密，绝不明文滞留。
- `strict_mcp_config=True`：忽略项目 `.mcp.json`/用户/插件/connector，杜绝容器读到宿主 MCP 配置。
- 每个 session 独立构造 `mcp_servers`，`tenant_id` 贯穿 `get_agent_tool_runtime`（DB 查询均带 `tenant_id` 条件）。

**SDK 规范约束（2026-10-07 对照 SDK 源文档补充）**：`mcp__dify_tools__*` 列进 `allowed_tools` 后，SDK 不再回调 `can_use_tool`、不进任何审批流（SDK 源文档 `can_use_tool` 定义：「Not invoked for calls auto-approved by allowed_tools」；660 行注释：「Don't also list the gated tools in allowed_tools」）。即「全直接执行」不可在运行时被工具级拦截；若要逐次放行/拦截 Dify 高危工具，只能另走 SDK `PreToolUse` hook（本需求对齐决策 2，不引入，留给 [agent-permission-hitl](./agent-permission-hitl.md)）。

## 5. 功能范围

### 5.1 做（本次目标）

- **`dify_tools` 配置接线**：`config_injection` 把 `config.tools.dify_tools` 解析成 `LaunchOptionsConfig` 新增字段（`dify_tools`），随 `AGENT_RUNNER_LAUNCH_CONFIG` 下发；`RuntimeLaunchRequest` 新增承接字段。
- **SDK-agnostic 桥接模块**（建议 `core/agent_sdk/adapters/dify_tool_bridge.py`）：每个 `AgentSoulDifyToolConfig` → 一个「工具描述符」（`name`/`description`/`json_schema`/callable 所需元数据），不 import SDK；`tool_name=None` 展开全量工具。
- **`build_options` mcp_servers 注入**：构造 `create_sdk_mcp_server("dify_tools", tools=[...])` 注入 `options.mcp_servers`，`mcp__dify_tools__*` 追加进 auto-approve；`@tool` 包裹留在 `claude_agent_sdk_runtime.py`。
- **容器→Node 工具执行通道**（新增 Node 内部端点）：容器 `@tool` 回调改为回传 `tenant_id` + 描述符 + 调用参数到 Node（复用 `NodeCompletionReporter` 同款 `Bearer` 内部通道），Node 侧新增 `_tool_call` 处理函数：`get_agent_tool_runtime` + `Tool.invoke` 消费 Generator + schema 用 `tool.get_llm_parameters_json_schema()`，返回结果给容器回调组装成 SDK 返回契约。

### 5.2 交给 TRD 探索决定

- `LaunchOptionsConfig` 扩展 `dify_tools` 的序列化形态——原样 `AgentSoulDifyToolConfig` 的 `model_dump`，还是收敛成更窄的描述符（避免把 `runtime_parameters` 的 FORM 参数、`name` 保留字段等冗余塞进容器 env）。
- Node 工具执行端点的**精确路由与鉴权/载荷契约**——复用 `/nodes/apps/{app_id}/roles/{role}/internal/...` 前缀下的哪个 handler 风格，`tenant_id`/`credential_ref`/`tool_name`/`tool_parameters` 的载荷布局；执行位置鉴权（Bearer control token 已在 `_authenticate_control_plane` 中间件统一）。
- `asyncio.to_thread` 是否包裹同步 `Tool.invoke`，避免阻塞 Node 事件循环（对应 ADR 负面 + 附件 upload 已有 `asyncio.to_thread` 先例）。
- `tool_name=None` 的展开究竟在哪里（容器启动时展开成 N 个 `@tool`，还是 Node 侧按 provider 动态解析全部工具名——决定 schema 是否可在容器内静态生成）。

### 5.3 明确不做（本次）

- MCP 工具作为外部网关的路线①（ADR 决策 1 已否决）。
- 工具级 HITL 审批 UI → [agent-permission-hitl](./agent-permission-hitl.md)；本需求只对齐 auto-approve。
- workflow-as-tool / RAG 检索（`DATASET_RETRIEVAL`）/ 密钥库 / cli_tools（见伞需求「不做」）。
- BLOB/FILE 工具的完整文件回传 → [agent-workspace-files](../01-需求池/agent-workspace-files.md)。

## 6. 整体架构与调用链

```text
AgentSoulConfig.tools.dify_tools (list[AgentSoulDifyToolConfig], 无 secret)
  → config_injection.build_launch_options_config  → LaunchOptionsConfig.dify_tools
  → AGENT_RUNNER_LAUNCH_CONFIG (JSON)
  → Runner 重建 RuntimeLaunchRequest.dify_tools
  → build_options:
       dify_tool_bridge 描述符 (SDK-agnostic)
         → @tool 包裹 (claude_agent_sdk_runtime.py)
         → create_sdk_mcp_server("dify_tools", tools=[...])
         → options.mcp_servers + auto-approve mcp__dify_tools__*
  → 容器内 Claude 调用 mcp__dify_tools__<name>
  → 容器 @tool 回调: 回传 tenant_id + 描述符 + 参数  →  Node 后端 /internal/... 工具执行端点
       (Node 侧 get_agent_tool_runtime(tenant_id, app_id, entity) → Tool.invoke
        凭证按 tenant_id + credential_ref.id 实时解密, strict_mcp_config=True 隔离宿主 MCP)
  → Node 返回结果 → 容器回调组装 {"content":[{"type":"text","text":...}]}
```

## 7. Run 级执行要求

- 工具调用结果经 SDK 回传，`tool_use`/`tool_result` 事件由既有 `SdkMessageTranslator` 路径流式回传（本需求不新造翻译器）。
- 每次回调是一个独立工具调用；不引入跨工具的编排或执行时序状态（工具本身的并发由 SDK 管理）。
- 同步 `Tool.invoke` 若耗时长，需评估是否 `asyncio.to_thread` 包裹，避免阻塞回调线程（§5.2）。

## 8. 非功能要求

- **租户隔离**：`tenant_id` 从 `App.tenant_id` 贯穿到 `get_agent_tool_runtime` 回调，凭证不跨租户。
- **安全**：凭证不进容器 env；`strict_mcp_config=True`；`credential_ref` 只存 id 引用不存 secret。
- **边界**：桥接模块 SDK-agnostic，`@tool` 包裹只在 `claude_agent_sdk_runtime.py`（唯一 import SDK 模块）。
- **可观测**：工具调用失败以 SDK 错误结果回传 Claude（`is_error`），不静默吞错。
- **资源**：生成器在回调内完整消费或显式关闭；异常路径不留未消费的 Generator。

## 9. 非目标

- 工具级 HITL 审批 UI（[agent-permission-hitl](./agent-permission-hitl.md)）。
- BLOB/FILE 完整文件回传（[agent-workspace-files](../01-需求池/agent-workspace-files.md)）。
- 把 Dify 工具双写到 Conversation/Message。
- 完整日志、监控、Token/费用统计（独立需求）。

## 10. 验收标准

1. `config_injection.build_launch_options_config` 全建出 `dify_tools` 字段；`config.tools.dify_tools` 非空时经 `AGENT_RUNNER_LAUNCH_CONFIG` 下发，现有 `allowed_tools` 等字段不回归。
2. `RuntimeLaunchRequest` 新增 `dify_tools`，`build_options` 据此构造 `mcp_servers`；无 dify_tools 时 `mcp_servers` 不注入（行为不变）。
3. 每个 `AgentSoulDifyToolConfig` 映射为一个 `mcp__dify_tools__<tool_name>` 工具，`tool_name=None` 的 provider 级条目展开为该 provider 当前全量工具。
4. 工具 schema 由 `tool.get_llm_parameters_json_schema()` 映射到 `@tool` 的 `input_schema`，FORM/隐藏参数不进 schema。
5. `@tool` 回调返回 `{"content":[{"type":"text","text":...}]}`，TEXT/JSON 拼接、BLOB/FILE 降级 marker。
6. `strict_mcp_config=True`，工具调用走 auto-approve，不进 HITL。
7. Dify 工具调用走 Node 工具执行端点 → `get_agent_tool_runtime`，凭证按 `tenant_id + credential_ref.id` 在 Node 侧实时解析，不落容器 env；容器 `@tool` 回调不执行 Dify 工具，只转发。
8. 桥接模块不 import SDK；`@tool` 包裹仅在 `claude_agent_sdk_runtime.py`。
9. 容器→Node 工具执行端点经 `_authenticate_control_plane` Bearer 鉴权，`tenant_id` + `app_id` + role 从可信请求重建，不信任容器传入的资源归属。
10. 自动化测试覆盖：`config_injection` 的 dify_tools 解析、`build_options` 的 mcp_servers 注入、描述符生成、schema 映射、容器回调转发契约、Node `_tool_call` 端点（含 `asyncio.to_thread` 包裹与生成器消费）。

## 11. 后续需求

- **agent-permission-hitl**：工具级 HITL 审批 UI + 反向放行/拦截通道。
- **agent-workspace-files**：BLOB/FILE 工具结果的完整文件回传与 workspace 落盘。
- **RAG 检索工具桥接**：`DATASET_RETRIEVAL`（知识库检索）走桥接。

## 相关决策

- [ADR: Dify 工具桥接通道选型（Route ② 进程内 `@tool` + 凭证隔离 + 全部类型 + schema 映射）](../10-决策记录/agent-tool-bridge-decisions.md)