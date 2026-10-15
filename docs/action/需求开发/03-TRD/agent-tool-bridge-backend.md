# Agent Dify 工具桥接 — 后端 TRD

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- PRD: [Agent Dify 工具桥接](../02-PRD/agent-tool-bridge.md)
- 需求来源: [agent-tool-bridge](../01-需求池/agent-tool-bridge.md)、[agent-tool-bridge-mcp](../01-需求池/agent-tool-bridge-mcp.md)、[agent-tool-bridge-native](../01-需求池/agent-tool-bridge-native.md)
- 关键决策: [Dify 工具桥接 — 通道选型与接入决策](../10-决策记录/agent-tool-bridge-decisions.md)（含决策 0 修正：`@tool` 回调在容器内，执行回传 Node）
- 复用基础 TRD: [Agent 第二期配置注入 — 后端](./agent-config-injection-backend.md)（`config_injection` / `AGENT_RUNNER_LAUNCH_CONFIG` 链路）
- 复用基础: [Agent Service API 决策](../10-决策记录/agent-service-api-decisions.md)（容器→Node 内部通道鉴权范式）

---

## 1. 背景与目标

Dify 工具桥接的目标是让「选中的 Dify 工具」以 `mcp__dify_tools__<tool_name>` 形态进入容器 SDK，工具执行按 `tenant_id` 实时解析凭证、跑在 **Node 后端进程内**（经窄 refactor 使 `get_agent_tool_runtime` 脱离 Flask `db.session`，改用 Node 已有的 `SessionFactory.create_session`）。全部四类 provider（builtin/api/plugin/mcp）统一走 `get_agent_tool_runtime`，桥接层不做类型分支；工具调用 auto-approve 直接执行。

### 原 Dify 工具执行层（实证锚点，2026-10-07 对照上游 dify-main）

原 Dify 中工具执行统一发生在 **Console API（app-generate 请求链路）**，入口链是 `agent_chat/app_runner.AppRunner.run` → `FunctionCallAgentRunner → ToolEngine.agent_invoke`（非某个独立进程，也非裸 `Tool.invoke`）。上游实证（文件行号取自 `langgenius/dify`）：

- `api/core/app/apps/agent_chat/app_runner.py:39,55`：`run(session: Session)` 由框架注入 `db.session`，内部 `create_session()` 作只读 session。
- `api/core/agent/base_agent_runner.py:69-77`：`BaseAgentRunner` 持有 `self.tenant_id` / `self.user_id` / `self.message` / `self.app_config`。
- `api/core/agent/base_agent_runner.py:145-151`：`ToolManager.get_agent_tool_runtime(tenant_id=self.tenant_id, app_id=self.app_config.app_id, agent_tool=tool, user_id=self.user_id, invoke_from=...)`。
- `api/core/agent/fc_agent_runner.py:327-329`：`ToolEngine.agent_invoke(session=session, tool=..., user_id=..., tenant_id=self.tenant_id, message=self.message, ...)` 后紧接 `session.commit()` / `session.close()`。

**执行层强依赖三样由 runner 传入的东西**：① request-scoped `db.session`（`ToolManager` 凭证分支 + `ToolEngine._create_message_files` 的 `sessionmaker(bind=db.engine)`）；② runner 实例上的 `self.tenant_id` / `self.user_id`（登录态，非 DB 反查）；③ `self.message`（Flask `Message` ORM，`ToolEngine.agent_invoke` 用它落 `MessageFile`）。

现有 `get_agent_tool_runtime` 调用者（`controllers/console/app/model_config.py:132/172`、`services/app_service.py:683`）全在 Console Flask 进程，`tenant_id` 取 `current_user.current_tenant_id`。

**推论**：旧 Dify 工具执行从未跑在 Node/容器；Node 是 AgentForge 新引入的进程。本桥接把「凭证重建 + 工具执行」的执行点搬到容器→Node 回传链上，但**不必搬 Console 的登录态 / `db.session`**；且因为 Node 无 `Message` 对象，**不能直接复用 `ToolEngine.agent_invoke`**——执行层复用点收到更下层的 `Tool.invoke` + `get_llm_parameters_json_schema`，三选一见架构设计《agent-tool-bridge-topology.md》§6。

本 TRD 已实证的**关键前提**（见 PRD §4.1 + ADR 决策 0，含 2026-10-07 进程实证修正）：

- `build_options` / `@tool` 回调运行在**容器内**（`agent_runner.py`，SDK 藏在 adapter 后），容器只有 `app_id`/role/instance，**无 `tenant_id`、无 DB、无 Flask session**。
- `get_agent_tool_runtime` + `Tool.invoke` 要 DB + 密钥绑定 tenant 的 AES 解密。**真耦合点只在凭证重建链的 `db.session`**（`tool_manager.py:228/249/308`）；`Tool.invoke` 的 `session` 参数是 `sqlalchemy.orm.Session`（`tool.py:13`），**本身不依赖 Flask**。
- **Node 已有直连 PG 先例**：`agent_node._attach_heartbeat` 建 `create_engine`+`configure_session_factory`；`model_proxy` resolver 用 `session_factory=SessionFactory.create_session`。因此工具执行可跑在 Node，落地需窄 refactor 把 `get_agent_tool_runtime` 四个 provider 分支的 `db.session` 换成 `SessionFactory.create_session`。
- 容器→Node 已有内部通道（`NodeCompletionReporter` → `/nodes/apps/{app_id}/roles/{role}/internal/completions`，Bearer control token）。

因此本桥接的落地分三段：

1. **描述符解析（provisioning 时）**：`resolve_provisioning_config`（`create_agent_app_instance_task.py`）已有 `app_id` + `tenant_id` + 完整 `AgentSoulConfig`，在这里解析出每个工具的描述符（`name`/`description`/`json_schema`/`provider_type`/`provider_id`/`credential_ref`/`tool_name`），随 launch config 下发容器。
2. **`@tool` 注册（容器侧）**：`build_options` 用描述符包 `@tool` + `create_sdk_mcp_server("dify_tools", ...)`，回调不是就地执行，而是回传 Node。
3. **工具执行（Node 侧，运行时）**：Node `http_surface` 新增工具执行端点，`get_agent_tool_runtime` + `Tool.invoke`（`SessionFactory.create_session`），返回给容器回调组装 SDK 返回契约。`tenant_id` 在 Node 侧经 `app_id` 反查（`_resolve_tenant_id_from_app`），非容器传入。

## 2. 数据流与调用链

```text
resolve_provisioning_config (Node, 有 tenant_id + config + DB)
  → dify_tool_bridge.resolve_dify_tool_descriptors(tenant_id, app_id, config.tools.dify_tools)
      → 对每个条目 get_agent_tool_runtime → get_llm_parameters_json_schema + description
      → [DifyToolDescriptor(name/description/json_schema/provider_type/provider_id/credential_ref/tool_name)]
  → 组装进 AGENT_RUNNER_LAUNCH_CONFIG (JSON)
  → 容器 agent_runner options_factory
  → build_options:
       @tool(name=mcp__dify_tools__<name>, description, input_schema=descriptor.json_schema)
         async handler → NodeDifyToolInvoker(node_url, app_id, role, token)
                         POST {tenant_id, tool 描述符, tool_parameters}
       create_sdk_mcp_server("dify_tools", tools=[...])
       options.mcp_servers + auto-approve mcp__dify_tools__*
  → 容器内 Claude 调用
  → Node http_surface._tool_call:
       get_agent_tool_runtime(tenant_id, app_id, entity) → asyncio.to_thread(Tool.invoke)
       → 消费 Generator → text
       → 返回 {content: [{type:text, text}]}
```

## 3. 描述符解析（Node 侧）

### 3.1 `dify_tool_bridge.py` 的职责（SDK-agnostic，Node 侧可 import）

新模块 `core/agent_sdk/adapters/dify_tool_bridge.py`，**不 import `claude_agent_sdk`**，产出纯数据描述符：

```python
@dataclass(frozen=True)
class DifyToolDescriptor:
    name: str                      # mcp 工具名分量（不含 mcp__dify_tools__ 前缀）
    description: str
    json_schema: dict[str, Any]    # get_llm_parameters_json_schema() 结果
    provider_type: ToolProviderType
    provider_id: str
    tool_name: str
    credential_ref: ...            # AgentSoulDifyToolCredentialRef 的 id/provider（无 secret）
```

提供：

- `resolve_dify_tool_descriptors(tenant_id, app_id, dify_tools: list[AgentSoulDifyToolConfig]) -> list[DifyToolDescriptor]`
  - 每个 `AgentSoulDifyToolConfig`：
    - `tool_name=None` → 用 provider controller 的 `get_tools()`（`get_builtin_provider`/`get_plugin_provider`/`get_mcp_provider_controller`/`get_api_provider`）展开成该 provider 全量 `tool_name`，每个展开成 descriptor；
    - `tool_name` 非空 → 单个 descriptor。
  - `json_schema` 用 `tool.get_llm_parameters_json_schema()`；`description` 用 tool entity 的描述字段（无描述能力则回退到 `tool_name`）。

> 展开 `tool_name=None` 的具体循环用 `ToolManager` 已封装的 `get_tool_runtime` 分支里 provider controller 的 `get_tools()`；不 import SDK、无副作用（仅 DB 读 + 凭证解析，无写）。

### 3.2 解析发生的位置与时机

在 `resolve_provisioning_config`（`create_agent_app_instance_task.py:125`）内、`build_runtime_env(config=config)` 之前/之后解析描述符，把它们**并入 `build_launch_options_config` 的产物**（或作为独立字段随 `AGENT_RUNNER_LAUNCH_CONFIG` 下发）。

**约束**：`config_injection.build_launch_options_config` 保持「无 DB、无 SDK、无副作用」（现有注释 + 单测已锁死这个语义），因此**不能**在其中调 `get_agent_tool_runtime`。描述符解析是一个**独立的新函数**，由 `resolve_provisioning_config` 调用，其输入是「已解析的 `LaunchOptionsConfig` + `tenant_id` + `app_id` + `config.tools.dify_tools`」。

序列化形态（PRD §5.2 交付项）：launch config 里 `dify_tools` 字段**只携带描述符**（`name/description/json_schema/provider_type/provider_id/tool_name/credential_ref.id/provider`），不携带 `runtime_parameters` 的 FORM 参数或 `name` 保留字段，避免把无关数据塞进容器 env。

### 3.3 失败降级

- 单个工具解析失败（provider 找不到 / 凭证不存在）→ 该工具 **跳过并记 warning**，不阻断整个 App 实例的 ensure（对齐 `resolve_provisioning_config`「resolution failure degrades」既有语义）。
- 全部工具都解析失败 → `dify_tools` 为空，容器不注入 `mcp_servers`（行为回退到「无工具」）。

## 4. 容器侧 `@tool` 注册

### 4.1 `RuntimeLaunchRequest` 扩展

`claude_agent_sdk_runtime.py:243` 新增：

```python
dify_tools: list[DifyToolDescriptor] | None = None
```

`agent_runner.options_factory`（`agent_runner.py:101-114`）补 `dify_tools=launch.get("dify_tools")`。

### 4.2 `build_options` 注入

在 `build_options`（`:315`）内：

1. 若 `request.dify_tools` 非空：
   - 对每个 descriptor 用 `@tool(name=f"mcp__dify_tools__{d.name}", description=d.description, input_schema=d.json_schema)` 包裹 `async handler(args)`；
   - `handler` 内调 `NodeDifyToolInvoker`（新的容器侧回传器，需 `node_url`/`app_id`/`role`/`token`），传 `{tenant_id, tool 描述符, tool_parameters=args}`，把 Node 返回的 `{content:[{text}]}` 直接作为 SDK 返回；
   - `create_sdk_mcp_server("dify_tools", tools=[...])` 注入 `options.mcp_servers`；
   - 把 `mcp__dify_tools__*` 追加进 auto-approve（`allowed_tools` 白名单）。
2. `strict_mcp_config=True` 显式开启。
3. `request.dify_tools` 为空 → 不注入 `mcp_servers`（行为不变）。

### 4.3 容器回传器（`NodeDifyToolInvoker`）

容器侧需要访问 Node 的 `node_url`/`token`。现有 `NodeCompletionReporter`（`agent_runner.py:138-158`）已从 env 组装 `node_url`/`app_id`/`role`/`instance_id`/`generation`/`token`。本需求评估二选一：

- **A**：复用/扩展 `NodeCompletionReporter` 的能力，抽一个「Node internal 调用的通用 transport」，工具执行与 completion 共用。
- **B**：新增 `NodeDifyToolInvoker`，独立组装，但 `node_url`/`token` 来源与 `NodeCompletionReporter` 完全一致。

> 交付 TRD 决策：优先 A（避免重复拼 `node_url` 与鉴权），但需确认 `NodeCompletionReporter` 的 retry/tieout 语义是否适合工具执行（工具可能长耗时，超时应更长）。

关键约束：**容器回调的 `tenant_id` 从哪来**。容器没有 tenant_id（只有 `app_id`）。工具执行需要 `tenant_id` 才能按租户解密凭证。方案：

- **Node 侧从 `app_id` 反查 `tenant_id`**（`_resolve_tenant_id(app_id)` 已有此函数），容器回传**只传 `app_id` + 描述符 + 参数，不传 `tenant_id`**；Node 端点按 `app_id` 反查 tenant，绝不信任容器提供的 tenant_id。这符合 api-tenant-boundary「不信任任务载荷的 tenant_id，从可信 apps 行重建」。

## 5. Node 侧工具执行端点

### 5.1 路由

`api/core/agent_sdk/node/http_surface.py` 新增一个 handler，落在既有 `prefix = /nodes/apps/{app_id}/roles/{runtime_role}` 下、`/internal/completions` 同级，建议：

```text
POST {prefix}/internal/tool-call
```

鉴权沿用 `_authenticate_control_plane` 中间件（Bearer control token）——与 `/internal/completions` 同款。

### 5.2 载荷契约（容器 → Node）

```json
{
  "app_id": "<str>",
  "provider_type": "builtin|api|plugin|mcp",
  "provider_id": "<str>",
  "tool_name": "<str>",
  "credential_ref": {"type": "tool", "id": "<str>", "provider": "<str>"},
  "tool_parameters": {"<name>": "<value>"}
}
```

**不含 `tenant_id`**（Node 侧按 `app_id` 反查，见 §4.3）。字段均由 Node 侧校验类型与归属。

### 5.3 执行（Node 侧）

```python
async def _tool_call(request) -> web.Response:
    key = _key(request)                      # app_id + runtime_role
    body = await request.json()
    # 校验 body 字段
    tenant_id = _resolve_tenant_id_from_app(key.app_id)   # 可信反查（apps.tenant_id），不信任载荷
    user_id = _resolve_tool_user_id(key.app_id)          # app owner / session owner，对齐 InvokeFrom.AGENT
    entity = AgentToolEntity(
        provider_type=ToolProviderType(body["provider_type"]),
        provider_id=body["provider_id"],
        tool_name=body["tool_name"],
        credential_id=body["credential_ref"]["id"],
    )
    tool = await asyncio.to_thread(
        ToolManager.get_agent_tool_runtime, tenant_id, key.app_id, entity,
        user_id=user_id, invoke_from=InvokeFrom.AGENT
    )
    result = await asyncio.to_thread(_invoke_and_collect, tool, body["tool_parameters"], session, user_id)
    return web.json_response(result)
```

**执行层复用点（§1 实证锚点约束）**：`ToolEngine.agent_invoke` 需要 `Message` 对象，Node 无此对象，故本端点不调 `agent_invoke`，改用 §1 三选一：

- **首选 C1**：只调 `tool.invoke(tenant_id=tenant_id, user_id=user_id, tool_parameters=...)` 消费其 `Generator[ToolInvokeMessage]`，并另取 `tool.get_llm_parameters_json_schema()`（如需 schema 校验）；不落 `MessageFile`、不构造 `Message`。
- **C2（退回 `agent_invoke` 语义）**：造最小瞬时 `Message`/`conversation_id`/`message_id` 假行；仅在需完整文本/文件语义时选。
- **C3**：`ToolEngine.generic_invoke(...)`（仍要 callback + session + user_id）。

落码前需用 `tool.py` 的 `invoke` 真实签名确认 C1 能否拿到 `prompt/message` 两张 message 的 `plain_text` 而不触 `MessageFile`；若实践半程依赖 `tool_engine` 的事件聚合，则退回 C2/C3。

**凭证重建的 DB 会话依赖（本需求的窄 refactor）**：`get_agent_tool_runtime` 的 BUILT_IN / API 分支用了 Flask `db.session`（`tool_manager.py:228/249/308`），Node 侧需替换为 `SessionFactory.create_session()`（plain SQLAlchemy，Node 的 `_attach_heartbeat` 已 `configure_session_factory`）。`Tool.invoke(session=...)` 的 `session` 参数本就是 `sqlalchemy.orm.Session`，直接传 Node 侧的 session 即可。此 refactor 需逐分支核对，不得误伤 Console 现有调用（Console 仍走 `db.session`）。

`_invoke_and_collect` 消费 `Tool.invoke` 的 Generator，TEXT/JSON 拼 `text`、BLOB/FILE/Variable 降级 marker，返回 `{"content": [{"type": "text", "text": ...}]}`。

### 5.4 错误语义

| 场景 | HTTP | code |
|---|---|---|
| body 字段缺失/类型错 | 400 | `invalid_request` |
| `app_id` 反查不到 tenant | 404 | `app_not_found` |
| provider/tool/凭证不存在 | 404 | `tool_not_found` |
| provider 类型不支持（workflow/app/dataset） | 422 | `unsupported_provider_type` |
| 工具执行异常 | 500 | `tool_invoke_failed`（错误详情回落 `is_error` 文本） |

## 6. 首期范围（对 PRD / ADR 决策 3）

- `BUILT_IN` / `API` / `PLUGIN` / `MCP` 四类，统一 `get_agent_tool_runtime`。
- `WORKFLOW` / `APP`（已删，`get_tool_runtime` raise `NotImplementedError`）、`DATASET_RETRIEVAL`（RAG 检索，伞需求「不做」）跳过。
- MCP 类工具（Dify 侧的 `MCPToolProvider`）同样走 `@tool` 回调 + Node 执行——不额外起外部 MCP 进程（ADR 决策 1：Route ② 统一）。

## 7. 多租户 / 安全边界

- 凭证不进容器 env：Node 侧每次 `get_agent_tool_runtime` 以 `tenant_id`（从 `app_id` 反查）+ `credential_ref.id` 实时解密。
- `strict_mcp_config=True`：容器忽略宿主 `.mcp.json`/用户/插件/connector。
- 容器回传**不携带 `tenant_id`**（只带 `app_id`），Node 侧 `_resolve_tenant_id_from_app` 反查，防容器伪造租户。
- Node 端点经 `_authenticate_control_plane` Bearer control token 鉴权，控制面 token 由 Node 侧分配，容器不可伪造。

## 8. 非功能约束

- **无副作用**：`config_injection` 与 `dify_tool_bridge` 的「描述符解析」尽量保持纯函数化；DB 读集中在 `resolve_provisioning_config` / `_tool_call` 的可信层。
- **事件循环不阻塞**：`get_agent_tool_runtime` 与 `Tool.invoke` 是同步 + DB/网络混合，Node 侧用 `asyncio.to_thread`（对齐 `http_surface.py` 附件 upload 现有先例）。
- **失败可观测**：工具调用失败以 `is_error` 文本回传 Claude，不静默吞错；Node 侧记 warning。

## 9. 出错与回退

- 描述符解析失败 → 跳过该工具（§3.3），容器降级。
- 容器回调时 Node 不可达 → 回调返回 `is_error` 文本（对齐 `NodeCompletionReporter` 的 retry-then-degrade 语义）。
- `tool_name=None` 展开时 provider 无工具 → 展开为空，跳过。

## 10. 待 TRD 实现阶段确认的细节（不影响主链路）

- `NodeCompletionReporter` vs 独立 `NodeDifyToolInvoker` 的复用边界与超时参数（§4.3）。
- `Tool.invoke` 需要 `session`/`user_id`/`conversation_id`/`app_id`/`message_id` 参数——Node 侧 `_tool_call` 从哪构造 `session`/`user_id`（对齐 `InvokeFrom.AGENT` / `ToolInvokeFrom.AGENT`，`user_id` 可能为 owner/session owner，待定）。
- `get_llm_parameters_json_schema(conversation_id, app_id, message_id)` 的调用参数与 `Tool.invoke` 的 `session` 来源一致性问题。

## 相关决策

- [ADR: Dify 工具桥接通道选型](../10-决策记录/agent-tool-bridge-decisions.md)（决策 0-3 + 5 处改动 + 凭证边界）
- [ADR: Service API 决策](../10-决策记录/agent-service-api-decisions.md)（容器→Node 内部通道鉴权范式本源）