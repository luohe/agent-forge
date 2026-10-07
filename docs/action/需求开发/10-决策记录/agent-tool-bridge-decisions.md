> 状态: 已确认 | 日期: 2026-10-06

# Dify 工具桥接 — 通道选型与接入决策

## 关联文档

- 伞需求: [agent-tool-bridge](../01-需求池/agent-tool-bridge.md)
- 子需求: [agent-tool-bridge-mcp](../01-需求池/agent-tool-bridge-mcp.md)（MCP 首批 + 桥接框架地基）
- 子需求: [agent-tool-bridge-native](../01-需求池/agent-tool-bridge-native.md)（内置/自定义 API/插件三类）
- 相关: [agent-permission-hitl](./agent-permission-hitl-decisions.md)（HITL 边界）、[agent-config-injection-decisions](./agent-config-injection-decisions.md)（工具白名单注入链路）
- SDK 参考: `.claude/source/claude-agent-sdk/python-sdk-cheatsheet.md`、`docs/action/API文档/python.md`

---

## 背景

`agent-tool-bridge` 伞需求已把 Dify 工具桥接拆成「MCP 首批 + 内置/自定义API/插件三类」两个子需求，并在 `agent-tool-bridge-mcp.md` 留下 4 个「进入 PRD/TRD 前」的待澄清问题，核心是两条技术路线的选型：

- **路线①**：把选中的 Dify 工具包装成 MCP server 暴露给容器 SDK（外部 MCP 网关）。
- **路线②**：用 SDK `@tool` + `create_sdk_mcp_server` 进程内适配，容器回调 Dify 后端执行。

本 ADR 沉淀本轮对这两条路线的选型结论，以及三个直接影响实现边界的决策：通道、审批策略、首期范围。结论基于真实 SDK 包与 `api/core/agent_sdk/` 代码的逐条核验，非文档推演。

## 决策

### 决策 1：通道 = Route ②（进程内 `@tool` + `create_sdk_mcp_server`），不是 MCP 网关，也不是裸 function-calling

**选 Route ②（进程内 `@tool` 回调）。** 关键事实（已核验）：

- Claude Agent SDK **没有**「不经 MCP、直接把自定义工具注入」的一等 API。工具只有两种来源：Claude Code 内置工具（`tools`/`allowed_tools`）与 MCP 工具（`mcp_servers`，命名 `mcp__<server>__<tool>`）。不存在 Message API 那种 `tools=[{name,schema}]` 的裸 function-calling 通道。
- `create_sdk_mcp_server(name, version, tools)` 返回 `McpSdkServerConfig(type="sdk", name, instance)`——**进程内**，`@tool` 装饰的 async 函数就是调用回调。对比 `McpStdioServerConfig`（起子进程）、`McpSSEServerConfig`/`McpHttpServerConfig`（连远程 server），四者是 `McpServerConfig` 联合的四种形态。
- 因此 Route ② 的本质仍是 MCP，只是用 SDK 的「进程内 SDK MCP server」形态承载，而非起外部 MCP 进程/网关。这与目标形态「能力层用 MCP」一致。

**路由到具体 provider**：内置/自定义API/插件三类统一走 `ToolManager.get_agent_tool_runtime(tenant_id, app_id, AgentToolEntity)` → 返回 `Tool` → `.invoke(...)` 产出 `ToolInvokeMessage`。MCP 类工具（Dify 侧的 `MCPToolProvider`）若 SDDK 侧已有外部 server，可复用同一 `@tool` 回调解包统一形态（首期见决策 3 范围）。

**理由**：Route ② 让凭证解析留在 Dify 后端进程内、跨进程无需序列化凭证、执行时序可控；Route ① 需要额外 MCP 网关进程并承担凭证串到宿主 config 的越权风险。

### 决策 2：审批策略 = 全部直接执行（走 auto-approve，不进 HITL）

Dify 工具接入后，其调用**默认直接执行**，不纳入 `can_use_tool`/`PermissionHandler` 的人工审批路径。落地方式：把 `mcp__dify_tools__*` 追加进 `ClaudeAgentOptions.allowed_tools`（SDK auto-approve 白名单），使这些工具在 SDK permission 流程里被静态放行。

**SDK 规范约束（2026-10-07）**：SDK 源文档明确 `can_use_tool`「never invoked for calls approved by allowed_tools」，且注释「Don't also list the gated tools in allowed_tools」——auto-approve 后 **不存在**「默认允许但可拦截」的中间态，本决策的「全部直接执行」是不可逆的静态放行；工具级逐次拦截只能另走 SDK `PreToolUse` hook。

**理由**：多租户下工具凭证已由 `get_agent_tool_runtime` 按 `tenant_id` 实时解析并隔离，容器侧不承担最终鉴权；工具调用的安全边界在凭证解析层而非交互审批层。工具级 HITL 审批 UI 仍归属 [agent-permission-hitl](./agent-permission-hitl-decisions.md)，本决策明确本需求只对齐 auto-approve，不引入审批。

### 决策 0：`@tool` 回调运行在容器内，Dify 工具执行须回传 Node 后端（2026-10-07 修正）

本 ADR「结构化结论」原文写「回调触发时以 tenant_id + credential_ref.id 实时解密」，字面暗示 `@tool` 回调内即可解密凭证。**实证推翻**：`build_options` 与 `@tool` 回调运行在**容器内**（`api/entrypoints/agent_runner.py`，SDK 藏在 Task 5 adapter 后），而 `get_agent_tool_runtime` 要 DB + 密钥绑定 tenant 的 AES 解密，只能跑在有 DB 直连的进程。容器只有 `app_id`/role/instance，无 `tenant_id`、无 DB、无 Flask session。

**原 Dify 事实锚点（2026-10-07 补充）**：原 Dify 工具执行统一在 **Console API Flask**（`ToolEngine.agent_invoke`/`generic_invoke`，`core/tools/tool_engine.py`），现 `get_agent_tool_runtime` 调用者也全在 Console（`current_user.current_tenant_id`）。但 AgentForge 容器/Node 不持 Console 登录态，故执行点落在 **Node**：Node 已有直连 PG（`SessionFactory.create_session`），落地窄 refactor 使 `get_agent_tool_runtime` 凭证重建脱离 Flask `db.session`（`tool_manager.py:228/249/308`），`tenant_id` 从 `app_id → apps.tenant_id` 可信反查，不新增 Console 跳点。

**修正后的执行链路**：容器 `@tool` 回调不执行 Dify 工具，而是把 `app_id` + 描述符 + 调用参数回传到 Node（复用 `NodeCompletionReporter` → `/nodes/.../internal/completions` 同款 Bearer 内部通道）；Node 侧新增工具执行 handler，在那里 `get_agent_tool_runtime` + `Tool.invoke` + 凭证解密（`SessionFactory.create_session`）。凭证解析与最终鉴权仍收敛在 Node 后端进程内，多租户边界不变（容器本就不该有 tenant/凭证）。

**上游实证补充（2026-10-07）**：原版 dify-main 的工具执行层是 `agent_chat/app_runner → FunctionCallAgentRunner → ToolEngine.agent_invoke`，强依赖 runner 传入的 `db.session` + `self.tenant_id`/`self.user_id` + `self.message`（Flask `Message` ORM，用于落 `MessageFile`）。因 Node 无 `Message` 对象，执行层复用点收到更下层的 `Tool.invoke` + `get_llm_parameters_json_schema`（不落 message 语义），而非直接搬 `ToolEngine.agent_invoke`；三选一见架构设计《agent-tool-bridge-topology.md》§6。

**理由**：维持「凭证解析留在后端、容器不承担最终鉴权」的原始正因，只是把执行点从容器回调挪到 Node 内部端点。Route ②（进程内 `@tool`）的选择不受影响——`@tool` 仍是容器侧 SDK MCP 工具的形态，回调内容从「就地执行」变为「转发 Node 执行」。

### 决策 3：首期范围 = 全部 provider 类型（builtin / api / plugin / mcp）

桥接层首期覆盖 `ToolProviderType` 的 `BUILT_IN`、`API`、`PLUGIN`、`MCP` 四类，统一经 `ToolManager.get_agent_tool_runtime` 解析。`WORKFLOW` / `APP` 已删（`get_tool_runtime` 中 `raise NotImplementedError`），跳过；`DATASET_RETRIEVAL` 归属 RAG 检索工具（伞需求「不做」）。

**理由**：`get_agent_tool_runtime` 已 cover 这四类的凭证解析、参数转换、runtime 参数解密，桥接层无需按类型分支；把范围压到「仅 plugin」反而要在回调里重造 provider 分派。

## 结构化结论（实现契约）

### 注入链路（5 处改动）

1. `config_injection.LaunchOptionsConfig` 新增 `dify_tools` 字段：`build_launch_options_config` 从 `config.tools.dify_tools` 解析，随 `AGENT_RUNNER_LAUNCH_CONFIG` 下发。
2. `RuntimeLaunchRequest`（`claude_agent_sdk_runtime.py:243`）新增 `dify_tools` 字段，承接自 launch config。
3. `build_options`（`:315`）据此构造 `create_sdk_mcp_server("dify_tools", tools=[...])` 并注入 `options.mcp_servers`，同时把 `mcp__dify_tools__*` 追加进 auto-approve。
4. 新增 SDK-agnostic 桥接模块（建议 `core/agent_sdk/adapters/dify_tool_bridge.py`）：每个 `AgentSoulDifyToolConfig` → 一个「工具描述符」（`name` / `description` / `json_schema` / callable 所需元数据），不 import SDK；`tool_name=None` 的 provider 级条目展开为该 provider 当前声明的全部工具。
5. `build_options` 把描述符包进 `@tool`（`claude_agent_sdk_runtime.py` 是唯一 import SDK 的模块）；**`@tool` 回调不是就地执行，而是回传 Node**（见决策 0）：Node 侧新增工具执行 handler（`get_agent_tool_runtime` + `Tool.invoke`）。

### 工具 schema 映射

`@tool` 的 `input_schema` 用 `tool.get_llm_parameters_json_schema()`（`core/tools/__base/tool.py:166`），该方法已把 FORM/隐藏参数剔除、只保留 LLM 可见参数，与 MCP 工具参数语义天然对齐。由于 schema 依赖 `get_agent_tool_runtime`（Node 侧），而 `@tool` 在容器侧，**schema 与描述符需在 Node 侧解析后、随 launch config 下发到容器**（见 TRD `tool_name=None` 展开位置）。

### 回调返回值契约

`@tool` 回调须返回 `{"content": [{"type": "text", "text": ...}]}`。Dify `Tool.invoke` 产出的 `ToolInvokeMessage`（TEXT/JSON/BLOB 等）在 **Node 工具执行 handler** 内消费 Generator，TEXT/JSON 拼成 `text`；BLOB/FILE 类资源暂以 marker/说明文本降级（文件承接见 [agent-workspace-files](../01-需求池/agent-workspace-files.md)）。Node 把拼好的 `text` 返回容器，容器回调组装成 SDK 返回契约。

### 凭证与多租户边界

- 凭证不进容器 `env`：每次回调触发时以 `tenant_id` + `credential_ref.id` 实时经 `create_provider_encrypter`（AES，密钥绑定 tenant）解密，绝不明文滞留。
- `strict_mcp_config=True`：限定只使用传入的 `mcp_servers`，忽略项目 `.mcp.json`/用户/插件/connector 配置，杜绝容器读到宿主 MCP 配置的越权。
- 每个 session 独立构造 `mcp_servers`，`tenant_id` 贯穿 `get_agent_tool_runtime` 全过程（DB 查询均带 `tenant_id` 条件），A 租户不可解析到 B 租户凭证。

### SDK 唯一 import 约束的处置

`claude_agent_sdk_runtime.py` 头部声明它是「唯一允许 `import claude_agent_sdk` 的模块」。核验结论：该约束目前是**文档意图**（TRD 与注释），**无 import 扫描测试落地**（`api/tests/` 下仅 contract 测试与 integration probe 合法 import SDK，无「仅此模块可 import」的强制检查）。为守住 clean-architecture 边界，桥接模块保持 SDK-agnostic（产出纯描述符），`@tool` 包裹留在 `claude_agent_sdk_runtime.py`；若后续要强约束，再补 import 扫描测试固化。

## 后果

### 正面

- 凭证解析、租户隔离、执行时序都收敛在 Dify 后端进程内，无跨进程凭证传递面。
- 复用 `get_agent_tool_runtime` 已有四类 provider 的分派，桥接层薄而统一。
- 通道与目标形态「能力层用 MCP」一致，且是 SDK 官方进程内路径。

### 负面

- Dify 工具调用不进 HITL，副作用工具无运行时人工拦截——若后续需要在多租户平台内对高危工具做交互式放行，须回到 `agent-permission-hitl` 子需求补齐（本决策已显式延后）。
- `@tool` 回调是 async 但 `Tool.invoke` 是同步 Generator，需在回调内处理同步执行 + 事件循环阻塞（长耗时工具可能阻塞 SDK 回调线程，需在实现阶段评估是否 `asyncio.to_thread` 包裹）。

### 风险

- 「内置工具是否即插件工具」仍待确认（`core/tools/builtin_tool/providers/` 目录已清空，`PluginToolProviderController` 继承 `BuiltinToolProviderController`）——若内置本质是插件，则决策 3 的「全部四类」实际收敛为「三类」，`get_agent_tool_runtime` 的 `BUILT_IN` 分支可能自然走插件路径。实现时以 `get_tool_runtime` 实际分支行为为准。

### 待关联目标

- 桥接框架地基 + MCP 首批的 PRD/TRD 尚未建立，本决策为其技术路线输入，建立后在对应场景文档添加本 ADR 链接。