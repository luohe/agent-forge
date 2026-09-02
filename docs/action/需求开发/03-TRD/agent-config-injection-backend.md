# Agent 配置注入（第一刀） — 后端 TRD

> 状态: 已完成 | 日期: 2026-09-01 | 完成口径更新: 2026-09-02（第一刀边界后端已交付；非第一刀项已拆出为独立需求，不属本 TRD 范围）
>
> 已交付（分支 `feat/agent-config-injection`，后端 297 测试通过，commit `c423f095`）：设计一 3-管道（模型名/凭证/endpoint 接线）、设计二 L1/L2 结构化注入、设计四 env.variables、第二刀 refresh_config 重建闭环。
> 未做 / 已拆出（不计入本 TRD 完成度）：设计三 HITL 双向通道 + M-2 限流透出 → [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)；E-3 发布数据层 + C-4 provider 校验 → [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md)；L3 文件能力 → [agent-workspace-files](../01-需求池/agent-workspace-files.md)。
> 实现偏差（与本 TRD 初稿不同，已按实际落地）：SDK 启动参数用单一 JSON env `AGENT_RUNNER_LAUNCH_CONFIG`（非分键）；config→env 解析在 `create_agent_app_instance_task.py` 而非独立 resolver；配置变更用 destroy+rebuild（`/recreate` 端点，保留数据目录）而非 fingerprint 智能判断。

> **代码基线**：本 TRD 的所有落点在 2026-08-31 对当前代码查实（含本会话已改的 `agent_runner.py` model 兜底、`container_manager.ensure` 缓存校验）。**文档不等同代码事实**——实现前仍需回查文件与 SDK 0.2.139。

## 关联文档

- PRD: [agent-config-injection](../02-PRD/agent-config-injection.md)
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- 前端 TRD（配合项，本文档不覆盖）: [agent-config-injection-frontend](./agent-config-injection-frontend.md)
- 接口契约（HITL 反向端点 + ensure 参数化，待建）: [../05-接口与数据契约/](../05-接口与数据契约/)
- 相关背景（新容器运行时链路、目录/隔离模型）: [claude-agent-sdk-client-migration-backend](./claude-agent-sdk-client-migration-backend.md)
- 相关背景（旧全局 Worker 链，删除前置）: `api/core/agent_sdk/worker.py`

## 概述

本文档覆盖"让 preview 容器链真正按 `AgentSoulConfig` 运行"的**后端技术方案**，对应 PRD 第一刀边界。四条工作线，按依赖顺序：

1. **3-管道（配置解析 + ensure 参数化）**：把 per-App 的 model + 凭证 + endpoint 从"节点级冻结 env"改为"provision 时按租户/App 解析、穿过 `ensure` 注入容器"。这是其余一切的地基。
2. **L1/L2 结构化注入（通道 A）**：`RuntimeLaunchRequest` + `build_options` 从"只带 model + 硬编码 bypass/全量工具"扩成"承载 system_prompt / permission_mode / allowed_tools / max_turns / effort"，去掉硬编码。
3. **HITL 双向通道（架构级）**：`build_options` 传 `can_use_tool` 回调；中性 union + SSE 加 `permission_request` / `question` 消息；Runner/Node 加回答端点；SessionActor 加第三种命令解开在途请求。
4. **零散**：env.variables 注入（通道 C）、限流系统消息透出、发布数据层接线。

**不覆盖**：前端渲染（审批 UI / 问题 UI / 工具实时渲染 reducer、采样参数隐藏、开场白）；L3 文件能力（归 agent-workspace-files）；Dify 工具桥接 / RAG / cli 自动装 / secret_refs（独立后续）。

## 现状事实基线（代码查实 2026-08-31）

| 落点 | 现状 | 缺口 |
|---|---|---|
| `RuntimeLaunchRequest`（`claude_agent_sdk_runtime.py:67-82`） | 字段仅 `session_id / model / cwd / claude_config_dir / resume / extra_env` | 无 system_prompt / permission_mode / allowed_tools / max_turns / effort |
| `build_options`（同文件 :85-100） | `tools`/`allowed_tools` = 硬编码 `ALL_TOOLS`（:61）；`permission_mode="bypassPermissions"`（:93）；无 `can_use_tool` | 权限/工具不来自配置；与 `AgentSoulSdkConfig` 闭集排除 bypass 矛盾；无审批回调 |
| `agent_runner.py:37-70` | `build_registry` 进程级读一次 `model`（env `AGENT_RUNNER_MODEL` ‖ `ANTHROPIC_MODEL`）；`options_factory` 每 session 重建但只填 model/cwd/config_dir | 全 App 共享单 model、单套配置；无 per-session 差异化配置来源 |
| `NodeAgentClient.ensure(app_id)`（`node_agent_client.py:80`） | POST `/ensure`，body 空 `{}` | 不携带 per-App model/凭证 |
| `ContainerManager.ensure(app_id, node_id, data_path)`（`container_manager.py:52`） | 本会话已加缓存-label 校验重建（:59-69） | 签名无 per-App 配置；**重建也不重注配置** |
| `DockerAppRuntime`（`docker_app_runtime.py`） | `provider_env` 构造期注入（:64/:70），`_environment()` 里 `env.update(self._provider_env)`（:171） | node 级冻结、tenant-agnostic |
| `agent_node.py:_provider_env()` | host env 白名单 4 键（`ANTHROPIC_BASE_URL/AUTH_TOKEN/API_KEY/MODEL`），节点启动读一次 | 一节点一套凭证，多租户洞 |
| `get_anthropic_runtime_credentials`（`credentials.py:36`） | 能按 `(tenant_id, provider, model)` 解析 `api_key + api_url` | **只被旧链 `worker.py:239` 调**，新链零调用 |
| provision（`create_agent_app_instance_task` → `agent_app_instance_service.create_instance` → `node_ensure` 闭包 → `NodeAgentClient.ensure`） | 全链只传 `app_id` | 无一步读 `active_config_snapshot_id` / snapshot |
| 旧链 `worker.py:_build_execution_config`（:230-255） | 读 snapshot → 产出完整 `SdkExecutionConfig`（含 api_key/api_url/全 knob） | **唯一真实注入配置的链**，是本需求要在新链复刻的样板 |
| SessionActor（`session_actor.py`） | 命令队列 `SendMessageCommand \| StopCommand`（:54）；reader 只认 `SdkTextDelta/SdkToolEvent/SdkResult`（:176） | 无"回答"命令；无接住 `can_use_tool` 回调的机制 |
| 中性 union（`sdk_runtime_port.py`）+ SSE（`sse_events.py`） | 三类中性消息；SSE 事件词表 5 个（message_accepted/message/agent_thought/message_end/error/agent_stopped） | 无 permission_request / question |

**样板对照（`SdkExecutionConfig`，`types.py:24-44`）**：旧链已有的完整注入形态字段——`model / system_prompt / max_turns / max_budget_tokens / effort / permission_mode / allowed_tools / disallowed_tools / api_key / api_url`。新链的目标就是把这套东西按 per-App 送进容器（api_key/api_url 走 env 通道 C，其余走启动参数通道 A）。**凭证纪律不变**：api_key 只活在内存执行配置，不落 snapshot/payload/log/git。

---

## 核心设计

### 设计一：3-管道（配置解析 + ensure 参数化）

**目标**：容器启动时带的是"这个 App 按其租户+配置解析出的 model/key/endpoint"，而非"节点 host env 冻结值"。

**新增：容器配置解析器（控制面，容器外）**。在 provision 入口按 owner chain 解析出一份 per-App 运行配置。放在 service 层（`agent_app_instance_service` 附近或新建 `agent_runtime_config_resolver`），职责：

```
resolve_runtime_config(app_id, tenant_id) -> AppRuntimeProvisionConfig:
  1. 读 Agent.active_config_snapshot_id → AgentConfigSnapshot → AgentSoulConfig
     （edit 态读活 DRAFT，published 态读冻结 snapshot；一期两态分叉写在此一处 —— 判断三"清晰解析点"）
  2. model = AgentSoulModelConfig.model；校验 model_provider == anthropic，否则拒绝（决策 2 / C-4）
  3. credentials = get_anthropic_runtime_credentials(tenant_id, provider, model) → api_key + api_url（C-2/C-3）
  4. 组装 AppRuntimeProvisionConfig（下）
```

**新增 DTO（控制面 → node，跨传输）**：`AppRuntimeProvisionConfig`。**只带容器启动必需的、且随配置变的部分**——注意分层：
- **随 ensure 注入容器 env（通道 C，凭证/endpoint/model 名）**：`model`、`api_key`、`api_url`、`env_variables`（决策 15）。
- **随 session 启动进 build_options（通道 A，L1/L2 语义参数）**：`system_prompt`、`permission_mode`（或菜单集）、`allowed_tools`、`max_turns`、`effort`。

> **关键分界**：通道 C（env）是**容器级、ensure 时注入、整容器一套**；通道 A（build_options）是**session 级、每次 open 时读**。model 名两处都要（env 供其它用途 + build_options 的 `model` 参数），一期让 build_options 的 model 仍来自 env（复用 `agent_runner.py:68` 已有的 `ANTHROPIC_MODEL` 兜底路径），**避免同时改两条注入路径**。L1/L2 语义参数是新增的 session 级注入，见设计二。

**ensure 链参数化（改签名，逐层加 config 参数）**：

```
NodeAgentClient.ensure(app_id, provision_config: dict)        # body 从 {} → provision_config
   → HTTP POST /nodes/apps/{app_id}/ensure  (body 带 config)
   → http_surface._ensure: 解析 body → manager.ensure(app_id, node_id, data_path, provision_config)
   → ContainerManager.ensure(..., provision_config)            # 传给 runtime，且缓存校验时纳入"配置是否变了"
   → DockerAppRuntime.ensure_instance(..., provision_config)   # 用 provision_config 覆盖 node 级 _provider_env
```

- `DockerAppRuntime`：`_environment()` 里 `env.update(self._provider_env)` 改为 `env.update(provision_config.env or self._provider_env)`——**per-App 配置优先，node 级 env 降级为无配置时的 fallback**（决策 3a"来源顺序：租户自配 → 平台托管 fallback → env"）。禁用节点级共享 key = 生产环境 `_provider_env` 不再放真 key，只保留平台托管 fallback。
- `ContainerManager`：本会话已有的缓存校验（:59-69）需扩一个维度——**配置变更也要触发重建**。当前只比对"容器是否还在"（label index）；改配置后容器还在，但跑的是旧 env。方案：`RuntimeRef` 或缓存项附带 `config_fingerprint`（provision_config 的哈希），`cached` 命中还需 `fingerprint 一致` 才复用，否则 destroy + 重建。**这是让"改配置生效"闭环的关键**，否则 PRD C-1~C-3 只在冷启动生效、改配置无感。

> **DDIA/幂等**：`config_fingerprint` 用稳定序列化（排序键 + 排除 api_key 明文，改用 key 的 hash 参与指纹，避免明文入内存指纹）。ensure 幂等：同 fingerprint 多次调用复用同容器。

**改动点小结（3-管道）**：

| 文件 | 变更 |
|---|---|
| 新建 `agent_runtime_config_resolver.py`（service 层） | `resolve_runtime_config`：owner chain → snapshot → AgentSoulConfig → `AppRuntimeProvisionConfig` |
| 新建 DTO `AppRuntimeProvisionConfig`（contracts 或 types） | env 部分（model/api_key/api_url/env_vars）+ 启动参数部分（prompt/permission/tools/turns/effort） |
| `agent_app_instance_service.create_instance` + `create_agent_app_instance_task` node_ensure 闭包 | 调 resolver，把 config 传给 `NodeAgentClient.ensure` |
| `node_agent_client.py:80` `ensure` | body `{}` → `provision_config` |
| `http_surface.py:_ensure` | 解析 body config → 传 manager |
| `container_manager.py:52` `ensure` | 加 `provision_config` 参数；缓存校验加 `config_fingerprint` 维度 |
| `docker_app_runtime.py` `ensure_instance` / `_environment` | 收 per-App config；`env.update` 改为 per-App 优先、node env fallback |
| `agent_node.py:_provider_env` | 生产不再放真 key（只留平台托管 fallback）；短期可留 `ANTHROPIC_AUTH_TOKEN` |

### 设计二：L1/L2 结构化注入（通道 A）

**`RuntimeLaunchRequest` 扩字段**（`claude_agent_sdk_runtime.py:67-82`）——加 L1/L2 语义配置，全部带默认值（不破坏现有构造）：

```python
@dataclass(frozen=True)
class RuntimeLaunchRequest:
    session_id: str
    model: str | None = None
    cwd: str = WORKSPACE_CWD
    claude_config_dir: str = CLAUDE_CONFIG_DIR
    resume: str | None = None
    extra_env: dict[str, str] = field(default_factory=dict)
    # 新增（L1/L2，通道 A）
    system_prompt: str = ""                              # I-1 追加式（见下）
    permission_mode: str = "default"                     # I-2 来自配置，默认非 bypass
    allowed_tools: tuple[str, ...] = ALL_TOOLS           # I-3 默认全量（空配置兜底语义待 PRD 确认）
    max_turns: int = 200                                 # I-4
    effort: str = "high"                                 # I-5
    can_use_tool: CanUseTool | None = None               # H-1 审批回调（见设计三）
```

**`build_options` 去硬编码**（同文件 :85-100）：

```python
def build_options(request: RuntimeLaunchRequest) -> ClaudeAgentOptions:
    env = {"CLAUDE_CONFIG_DIR": request.claude_config_dir, **request.extra_env}
    return ClaudeAgentOptions(
        tools=list(request.allowed_tools),               # 不再硬编码 ALL_TOOLS
        allowed_tools=list(request.allowed_tools),
        setting_sources=["project", "local", "user"],
        include_partial_messages=True,
        permission_mode=request.permission_mode,          # 不再硬编码 bypass
        can_use_tool=request.can_use_tool,                 # 非 bypass 时接审批
        max_turns=request.max_turns,
        # system_prompt 追加式：按 SDK 0.2.139 preset+append 形态（★待核实字段名）
        system_prompt=_append_system_prompt(request.system_prompt),
        # effort：SDK 已确认支持（cheatsheet；client-migration 决策 9）
        ... (cwd/env/model/session_id/resume/session_store 不变)
    )
```

**I-1 追加式 system_prompt（★最大待核实点）**：决策 1 要"claude_code preset + append 人设"，非替换（旧链是 `--system-prompt` 替换式）。SDK 0.2.139 的 `ClaudeAgentOptions.system_prompt` 追加式的确切字段形态需回查（可能是 `{"type":"preset","preset":"claude_code","append":"..."}` 之类的结构，或独立的 append 字段）。**实现前必须核准**，落在 `_append_system_prompt` helper 里隔离。

**I-3 工具白名单的 SDK 语义陷阱（查实，重要）**：python.md:826/852 明确——`allowed_tools` 里的工具会被**自动批准、绕过 `can_use_tool`**；未列入的工具才 fall through 到 `permission_mode`/`can_use_tool`。这意味着：
- 若把工具集全塞进 `allowed_tools`，审批回调（H-1）永远不触发——HITL 形同虚设。
- 正确接法：`allowed_tools` 表达"要不要暴露给 Agent"（收窄工具集，决策 6 的硬闸），但**需要审批的危险工具不能同时进 allow 名单**，否则跳过审批。工具集限定另有机制：`tools`（暴露哪些工具）vs `allowed_tools`（自动放行哪些）需在实现时分清。`AskUserQuestion` 是例外——即使 allow 也必到 `can_use_tool`（正好用于 H-6 问用户）。
- **待实现时定**：`allowed_tools`（自动放行）与"编辑者选的工具集"（暴露范围）如何映射。倾向：编辑者选的工具集 = `tools`（暴露范围）；`allowed_tools` 仅放"无需审批的安全工具"，危险工具留给 `can_use_tool` + permission 菜单。

**注入来源接线**：`agent_runner.py` 的 `options_factory` 目前进程级只读 model。L1/L2 语义参数（system_prompt/permission/tools/turns/effort）是 per-App 的，需从容器内可读的来源取。两个选项：
- **(a) 容器 env**：provision 时把这些也写进容器 env（通道 C），`build_app` 读进 `build_registry`，进程级一套。简单，但 per-App 一套、改配置需重建容器（与设计一的 fingerprint 重建对齐）。
- **(b) Runner 启动参数**：通过 ensure 时的 provision_config 写入容器内一个配置文件，Runner 读。
- **一期取 (a)**：与设计一的"config 变更→fingerprint→重建"闭环一致，最简单，无需容器内配置文件管线。env 键名如 `AGENT_RUNNER_SYSTEM_PROMPT`/`AGENT_RUNNER_PERMISSION_MODE`/`AGENT_RUNNER_ALLOWED_TOOLS`（逗号分隔）/`AGENT_RUNNER_MAX_TURNS`/`AGENT_RUNNER_EFFORT`。**注意**：system_prompt 可能很长且含特殊字符，env 传递需评估长度限制；过长则回退 (b) 配置文件。

### 设计三：HITL 双向通道（架构级，最重）

**问题本质**（决策记录）：SDK 有完整双向控制协议（`can_use_tool` 回调、interrupt、set_permission_mode），但我们的链路整条单向。`can_use_tool` 不在 `receive_messages()` 消息流里——它是 `ClaudeAgentOptions` 上的 **async 回调**，SDK 在需要审批时 `await` 它。SessionActor 是 asyncio，可以让回调挂起等一个 future，由"回答命令"完成它。

**SDK 回调契约（查实，cheatsheet + python.md）**：
```
CanUseTool = Callable[[str, dict[str, Any], ToolPermissionContext], Awaitable[PermissionResult]]
PermissionResultAllow(behavior="allow", updated_input?, updated_permissions?)
PermissionResultDeny(behavior="deny", message?, interrupt?)
```
`AskUserQuestion` / `ExitPlanMode` 不是独立 SDK 消息类型，是普通 `ToolUseBlock`；但 `AskUserQuestion` 会**必定到 `can_use_tool`**（即使被 allow）——所以"问用户"也走这条回调通道，不是走消息流。

**五段改动（runtime → 前端全链路，后端负责 1-4）**：

**1. runtime 传回调（`claude_agent_sdk_runtime.py`）**
- `build_options` 传 `can_use_tool=request.can_use_tool`（设计二已列）。
- 回调实现不在 adapter 里写死——adapter 只负责把 SDK 回调**转成中性事件 + 等中性回答**。定义一个中性回调协议，由 SessionActor 注入具体实现（见 4）。adapter 层把 `(tool_name, input, context)` 包成中性 `SdkPermissionRequest`，`await` 一个由 SessionActor 提供的 resolver，拿到中性 `PermissionAnswer` 再转回 `PermissionResultAllow/Deny`。
- **难点**：`RuntimeSession` 当前只有 `send/messages/interrupt/disconnect`。回调是 SDK 在其内部 event loop 里调的，需要一条路把"请求"送到 SessionActor 的 `_out` 队列、把"回答"从 SessionActor 送回回调。用一个 per-session 的 `asyncio.Future` 表按 `request_id` 索引：回调建 future + 投请求事件 → await future；回答命令 set future 结果。

**2. 中性 union + SSE 事件（`sdk_runtime_port.py` + `sse_events.py` + `contracts.py`）**
- 中性 union 加 `SdkPermissionRequest`（tool_use_id/tool_name/input/request_id）。`question`（AskUserQuestion）作为 permission_request 的一个子类型或独立类型——因为它也是走 can_use_tool 的 tool_use，一期可统一成 `permission_request`，前端按 `tool_name == "AskUserQuestion"` 区分渲染成问题选项。
- SSE 加 `permission_request` 事件构造器（`sse_events.py`，仿 `agent_thought` :73-84）。事件词表从 5/6 个扩到 7 个。带单调 sequence（与现有一致）。

**3. Runner/Node 回答端点（`http_surface.py` + `runner` HTTP surface + `node_agent_client.py` + `runner_proxy.py`）**
- Runner surface 加 `POST /sessions/{session_id}/permissions/{request_id}`，body `{behavior: allow|deny, updated_input?, message?}` → 路由到 SessionActor 的"回答"入口。
- Node `http_surface` 加对应转发端点，`runner_proxy` 加透传，`NodeAgentClient` 加 `answer_permission(app_id, session_id, request_id, answer)` 方法（仿 `stop` :88）。
- Console API controller 加对应路由（`preview_sessions.py` 附近），thin adapter 转发。

**4. SessionActor 第三种命令（`session_actor.py` + `contracts.py`）**
- `contracts.py` 加 `AnswerPermissionCommand(request_id, behavior, updated_input?, message?)`。
- `_commands` 队列类型 `SendMessageCommand | StopCommand | AnswerPermissionCommand`（:54）。
- SessionActor 持 `_pending_permissions: dict[str, asyncio.Future]`。
- 回调路径：adapter 的中性回调 → SessionActor 提供的 handler → 建 `request_id` + future 存 `_pending_permissions` → 投 `permission_request` 事件到 `_out`（走 reader 的 emit 路径，或直接 emit）→ `await future`。
- 回答路径：`AnswerPermissionCommand` 出队 → `_pending_permissions.pop(request_id).set_result(answer)` → 回调 future 完成 → adapter 转回 `PermissionResult` 给 SDK。
- **并发注意**：回调发生在 reader/SDK 侧，回答来自 writer 侧队列，future 跨两侧——asyncio 单线程内 future 线程安全。`can_use_tool` 挂起时 Run 仍"活着"（未 terminal），writer 的 `_run_done` 未 set，新消息会排队——这正确（用户应先答审批再发新消息），但要确保 `AnswerPermissionCommand` **不被 `_run_done.wait()` 挡住**（它不是 `_handle_message`，应在 `_writer_loop` 里优先处理，或走独立入口不进 `_run_done` 门）。
- 超时：审批长期无人答会挂住 Run。加超时（future `wait_for`）→ 超时按 deny 处理 + 发提示事件，避免 Run 永久挂起。

**★ HITL ↔ permission 顺序依赖（决策记录关键）**：只要 permission 菜单给非 bypass 档，SDK 就发 `can_use_tool`，**必须 1-4 全通否则会话卡死**。因此设计二的"去 bypass"与设计三**必须同批上线**，不能只做设计二。反之设计三做好，preview 才敢用非 bypass（危险工具走审批）——这是本需求"preview 非 bypass 安全运行"验收口径的技术前提。

### 设计四：零散

**E-1 env.variables 注入（通道 C，决策 15）**：`AgentSoulEnvConfig.variables` 的明文变量 → provision_config 的 `env_variables` → 容器 env（设计一已含通道）。补齐"新容器链 env 注入"——现 `extra_env`（`RuntimeLaunchRequest`）是 build_options 级的 SDK env，容器级 env 走 DockerAppRuntime `_environment`。env.variables 属容器级（供容器内工具/脚本读），走 DockerAppRuntime 通道 C。**安全**：只注明文 variables，secret_refs 一期不做（决策 16）；变量名做校验（防覆盖 `ANTHROPIC_*`/`AGENT_RUNNER_*`/`PATH` 等系统键）。

**M-2 限流系统消息透出（消息链路）**：`SdkMessageTranslator.translate`（:115-126）现在把 `SystemMessage`/`RateLimitEvent` 归入 `return []` 静默丢弃。改为翻译成中性 `SdkSystemNotice`（kind + message）→ SSE `system_notice` 事件 → 前端提示。**低成本**，但要核实 SDK 0.2.139 的 RateLimitEvent 结构。thinking 一期仍丢弃（决策：不做）。

**E-3 发布数据层接线（判断三，路径甲）**：新增 publish 动作（service + controller），**只做数据层，不做双实例**：
```
publish(app_id, tenant_id):
  1. 读活 DRAFT 配置（AgentConfigDraft 或当前编辑态来源）
  2. 建 AgentConfigSnapshot（冻结）
  3. Agent.active_config_snapshot_id 指向新 snapshot
  4. Agent.active_config_is_published = True   ← 首次真正接线该标志（现全仓只写 False）
```
edit 态读活 DRAFT、published 态读冻结 snapshot 的分叉，写在设计一 resolver 的"清晰解析点"（判断三的 0 实现钩子——将来换"按 role 取不同实例"改一处）。**一期 edit/published 共用容器**（路径甲欠债：L3 上线时必须同步做双实例，已记账）。

> **数据层澄清（与决策记录一致，避免误读）**：核实确认 `AgentConfigSnapshot` + `active_config_snapshot_id` **是活跃的**（旧链在读写、建 App 时写 v1 空配置）——决策记录数据层现状段已正确指出这点。零生产读写的只是 `AgentConfigDraft` + `AgentDebugConversation` 两表。所以 E-3 publish 接线是"首次写 `active_config_is_published=True`"，不是"首次用 snapshot 表"。

---

## 模块结构

```
控制面（容器外，Console API 进程）
  services/agent_runtime_config_resolver.py        ★新建：owner chain → snapshot → AppRuntimeProvisionConfig
  services/agent_app_instance_service.py           改：create_instance 调 resolver
  services/agent_publish_service.py（或并入现有）  ★新建：publish 数据层动作（E-3）
  tasks/create_agent_app_instance_task.py          改：node_ensure 闭包传 provision_config
  controllers/console/agent/preview_sessions.py    改：加权限回答路由（H-3 Console 侧）
  core/agent_sdk/adapters/node_agent_client.py      改：ensure 带 config；加 answer_permission
  core/agent_sdk/application/contracts.py           改：AppRuntimeProvisionConfig、AnswerPermissionCommand、新 SseEvent 类型

Node Agent（容器外，节点进程）
  core/agent_sdk/node/http_surface.py               改：_ensure 解析 config；加权限回答转发端点
  core/agent_sdk/node/container_manager.py          改：ensure 带 config；缓存校验加 config_fingerprint
  core/agent_sdk/node/runner_proxy.py               改：加权限回答透传
  core/agent_sdk/adapters/docker_app_runtime.py     改：ensure_instance 带 config；_environment per-App 优先
  entrypoints/agent_node.py                         改：_provider_env 生产不放真 key

容器内（Runner 进程）
  entrypoints/agent_runner.py                       改：build_registry/options_factory 读 L1/L2 env → RuntimeLaunchRequest
  core/agent_sdk/adapters/claude_agent_sdk_runtime.py 改：RuntimeLaunchRequest 扩字段；build_options 去硬编码 + can_use_tool；translate 透限流；_append_system_prompt
  core/agent_sdk/application/runner/session_actor.py 改：第三种命令 + _pending_permissions future
  core/agent_sdk/application/runner/sdk_runtime_port.py 改：中性 union 加 SdkPermissionRequest/SdkSystemNotice
  core/agent_sdk/application/runner/sse_events.py    改：加 permission_request/system_notice 构造器
  core/agent_sdk/application/runner/http_surface.py（Runner surface）改：加权限回答端点
```

## 修改清单

| 文件 | 变更 | 对应 |
|------|------|------|
| `services/agent_runtime_config_resolver.py` | 新建：解析 per-App 运行配置 | 3-管道 C-1~C-4 |
| `contracts.py` | 加 `AppRuntimeProvisionConfig` DTO、`AnswerPermissionCommand`、新 SSE 事件类型 | 3-管道 / HITL |
| `agent_app_instance_service.py` + `create_agent_app_instance_task.py` | provision 调 resolver、传 config | 3-管道 |
| `node_agent_client.py` | `ensure` 带 config；加 `answer_permission` | 3-管道 / HITL |
| `http_surface.py`（node） | `_ensure` 解析 config；加权限回答转发 | 3-管道 / HITL |
| `container_manager.py` | `ensure` 带 config；缓存校验加 `config_fingerprint`（改配置触发重建） | 3-管道 |
| `docker_app_runtime.py` | `ensure_instance` 带 config；`_environment` per-App 优先、node env fallback | 3-管道 / E-1 |
| `agent_node.py` | `_provider_env` 生产不放真 key（禁 node 级共享） | 3a 安全 |
| `claude_agent_sdk_runtime.py` | `RuntimeLaunchRequest` 扩字段；`build_options` 去硬编码 bypass/ALL_TOOLS + `can_use_tool` + 追加式 prompt；translate 透限流 | L1/L2 / HITL / M-2 |
| `agent_runner.py` | `build_registry`/`options_factory` 读 L1/L2 env 填 `RuntimeLaunchRequest` | L1/L2 注入来源 |
| `session_actor.py` | 第三种命令 `AnswerPermissionCommand`；`_pending_permissions` future 表；回调 handler + 超时 | HITL |
| `sdk_runtime_port.py` | 中性 union 加 `SdkPermissionRequest`/`SdkSystemNotice` | HITL / M-2 |
| `sse_events.py` | 加 `permission_request`/`system_notice` 构造器 | HITL / M-2 |
| Runner `http_surface.py` | 加 `POST /sessions/{id}/permissions/{request_id}` | HITL H-3 |
| `runner_proxy.py` | 加权限回答透传 | HITL |
| `preview_sessions.py`（Console） | 加权限回答路由（thin adapter） | HITL H-3 |
| `agent_publish_service.py` | 新建：publish 冻结 snapshot + 置 is_published | E-3 |
| 各对应 `api/tests/unit_tests/...` | 每项配套单测（见验证方式） | 全部 |

## 配置变更

- **新增容器 env 键（per-App，provision 注入）**：`AGENT_RUNNER_SYSTEM_PROMPT` / `AGENT_RUNNER_PERMISSION_MODE` / `AGENT_RUNNER_ALLOWED_TOOLS` / `AGENT_RUNNER_MAX_TURNS` / `AGENT_RUNNER_EFFORT`（L1/L2 注入来源方案 a）；`ANTHROPIC_API_KEY` / `ANTHROPIC_BASE_URL` / `ANTHROPIC_MODEL`（per-App 覆盖 node 级）；App 声明的 env.variables。
- **移除/降级**：生产 `agent_node.py:_provider_env` 不再从 host env 取真 `ANTHROPIC_API_KEY`（保留平台托管 fallback 路径）。**这是行为变更**——部署侧需确认租户凭证解析已就绪再切，否则容器起来无 key。分阶段：先让 per-App 注入生效并验证，再摘 node 级 key。
- 无 DB migration（`AgentConfigSnapshot`/`active_config_*` 列已存在；publish 只是首次写 True）。

## 验证方式

- **后端单测**（仓库根 `uv run --project api pytest <路径>`；integration 默认 CI-only）：
  - `resolve_runtime_config`：给定 snapshot fixture → 断言产出 model/api_key/api_url/env/L1L2 正确；non-anthropic provider 拒绝。
  - `build_options`：断言 permission_mode/allowed_tools/max_turns/effort/can_use_tool 来自 request 而非硬编码；`bypassPermissions` 不再出现在默认路径；追加式 prompt 形态。
  - `ContainerManager.ensure`：同 fingerprint 复用、fingerprint 变触发重建、容器被外部删触发重建（本会话已有校验的扩展）。
  - `SessionActor` HITL：注入一个会触发 `can_use_tool` 的 fake runtime → 断言 `permission_request` 事件发出 + Run 挂起 → `AnswerPermissionCommand` 到达 → 回调完成 allow/deny → Run 继续；超时按 deny + 提示。
  - `SdkMessageTranslator`：RateLimit/System 消息 → `SdkSystemNotice`（不再丢弃）。
  - `publish`：DRAFT → snapshot → `active_config_snapshot_id` 指向 + `is_published=True`。
- **多租户边界**（`/tenant-boundary-review`、`/agent-runtime-security`）：两租户 key/endpoint 不串；provision_config 从可信 owner chain 重建（不信 payload）；api_key 不落 snapshot/log。
- **真实浏览器 E2E**（配合前端）：配不同模型/权限/工具 → 生效；非 bypass 危险工具 → 审批流不卡死；AskUserQuestion → 作答；限流提示；改配置 → 重建生效。
- **格式/类型**：`dev/reformat`、`dev/ty-check`（或 `dev/pyrefly-check-local api/core/agent_sdk`）。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| **删 node 级共享 key 后容器无 key** | 所有 agent 起不来 | 分阶段：先让 per-App 注入生效验证，再摘 node key；平台托管 fallback 兜底 |
| **改配置不重建 → 新配置无感**（本会话缓存校验只管容器存在性） | 编辑者改了配置但 agent 还跑旧的 | `config_fingerprint` 纳入缓存校验，配置变→destroy+重建（设计一核心） |
| **SDK 追加式 system_prompt 字段形态未定** | I-1 落不了地 | 隔离在 `_append_system_prompt`；实现前按 0.2.139 核准（★待核实） |
| **allowed_tools 自动放行绕过 can_use_tool** | HITL 形同虚设（危险工具进 allow 就跳过审批） | 分清 `tools`（暴露）vs `allowed_tools`（自动放行）；危险工具不进 allow，留给 can_use_tool（查实 python.md:852） |
| **HITL 必须与去 bypass 同批**，否则非 bypass 会话卡死 | 会话挂起无人接 | 设计二"去 bypass"与设计三绑定上线；审批超时按 deny 兜底 |
| **can_use_tool 挂起期间新消息/回答的队列语义** | 死锁或回答被 `_run_done` 挡住 | `AnswerPermissionCommand` 不走 `_run_done` 门；future 跨 reader/writer 单线程安全；加超时 |
| system_prompt 过长塞 env 的长度限制 | env 注入失败 | 评估长度；过长回退容器内配置文件（方案 b） |
| provision_config 明文含 api_key 入内存/日志 | 凭证泄漏 | fingerprint 用 key 的 hash 不用明文；DTO 不进 log；沿用旧链"api_key 只在内存"纪律 |
| 路径甲：edit/published 共用容器 + transcript | 编辑污染"发布版行为"、L3 上线即污染 | 一期内部可忍（记账）；留 role 钩子；L3 上线时同步做双实例 |
| 缩小 ALL_TOOLS 破坏依赖全量工具的现有 preview | 现有会话工具不可用 | 空配置兜底语义待 PRD 确认（默认全量 vs 最严）；灰度 |

## 待核实项（实现前回查）

- **SDK 0.2.139 追加式 `system_prompt` 确切字段形态**（决策 1 / I-1）——最高优先，落 `_append_system_prompt`。
- `ClaudeAgentOptions` 是否有 `max_turns`/`effort`/`can_use_tool` 的确切字段名与类型（cheatsheet 已确认存在，核实签名）。
- `max_tokens`（model_settings，决策 4 / I-8）在 SDK 的确切落点——一期可缓做。
- SDK `RateLimitEvent`/`SystemMessage` 0.2.139 结构（M-2 翻译目标）。
- `ToolPermissionContext` 携带的字段（审批 UI 需展示什么信息）。
- env 传 system_prompt 的长度上限（决定方案 a vs b）。
- `AgentConfigDraft` 与"编辑态活配置来源"的实际关系（E-3 publish 读哪份 DRAFT；核实确认 Draft 表零生产读写，编辑态当前实际存哪）。
- Console → Node 权限回答端点的鉴权（内部网络，沿用现有 posture）。
