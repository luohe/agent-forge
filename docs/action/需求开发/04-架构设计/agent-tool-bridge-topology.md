# Agent Dify 工具桥接 — 架构与网络拓扑（Node 直连方案）

> 状态: 草稿 | 日期: 2026-10-07

## 关联文档

- PRD: [Agent Dify 工具桥接](../02-PRD/agent-tool-bridge.md)
- TRD: [Agent Dify 工具桥接 — 后端](../03-TRD/agent-tool-bridge-backend.md)
- 决策记录: [Dify 工具桥接 — 通道选型与接入决策](../10-决策记录/agent-tool-bridge-decisions.md)

---

## 前置事实（实证结论）

| 进程 | 有什么 | 缺什么 |
|---|---|---|
| 容器 `agent_runner` | `AGENT_RUNTIME_APP_ID` / `AGENT_NODE_CALLBACK_URL` / `AGENT_RUNTIME_ROLE` / `AGENT_NODE_CONTROL_TOKEN`（node_url + token） | 无 `tenant_id`、无 DB、无 Flask session |
| Node `agent_node`/`http_surface` | 直连 PG（`SessionFactory.create_session`，`_attach_heartbeat` 已建 engine + `configure_session_factory`） | `get_agent_tool_runtime` 依赖 Flask `db.session`；无 tenant 反查函数 |
| Console API | 唯一能真正跑 `get_agent_tool_runtime`（`db.session` + `current_user.current_tenant_id`） | 容器/Node 都不持 Console 登录态 |
| Celery worker | `resolve_provisioning_config` 有 `app_id`+`tenant_id`+完整 config | — |

**原版 dify-main 工具执行层（对照上游源码实证，2026-10-07）**：

调用链（文件行号取自上游 `langgenius/dify`）：

| 上游文件 | 行 | 事实 |
|---|---|---|
| `api/core/app/apps/agent_chat/app_runner.py` | :39, :55 | `AppRunner.run(session: Session, ...)` 由框架注入 `db.session`，内部 `create_session()` 作只读 session |
| `api/core/agent/base_agent_runner.py` | :69-77 | `BaseAgentRunner` 持有 `self.tenant_id` / `self.user_id` / `self.message` / `self.app_config` |
| `api/core/agent/base_agent_runner.py` | :145-151 | `ToolManager.get_agent_tool_runtime(tenant_id=self.tenant_id, app_id=self.app_config.app_id, agent_tool=tool, user_id=self.user_id, invoke_from=...)` |
| `api/core/agent/fc_agent_runner.py` | :327-329 | `ToolEngine.agent_invoke(session=session, tool=..., user_id=<runner>, tenant_id=self.tenant_id, message=self.message, ...)` + **紧接 `session.commit()` / `session.close()`** |

**推论**：原版 dify-main 工具执行既不是「某个独立进程」，也不是 `Tool.invoke` 裸调用，而是 **Console API（app-generate 请求链路）内 `FunctionCallAgentRunner` → `ToolEngine.agent_invoke`**，强依赖三样由这一层传入的东西：

1. **request-scoped 的 `db.session`**（`ToolManager` 凭证分支 + `ToolEngine._create_message_files` 的 `sessionmaker(bind=db.engine)`）；
2. **runner 实例上的 `self.tenant_id` / `self.user_id`**（来自登录态，非从 DB 反查）；
3. **`self.message`（Flask `Message` ORM 对象）**——`ToolEngine.agent_invoke` 需要它来落 `MessageFile` 与 message 语义。

**本桥接因此新增一个堵点（此前拓扑未标注）**：Node 侧无 `Message` 对象，复用执行层时不能直接调 `ToolEngine.agent_invoke`。候选解见图 4「落地范围修正」——构造最小 `Message`（无写）、改走 `ToolEngine.generic_invoke`（同样要 callback + session）、或 Node 侧只调 `Tool.invoke` + `get_llm_parameters_json_schema` 而不落 message 语义。

---

## 1. 架构拓扑（进程 + 数据流）

```mermaid
flowchart TD
    subgraph CONSOLE["Console API — Flask :5001（仅配置管理）"]
        C1["AgentSoulConfig.tools.dify_tools<br/>（持久化配置，无 secret）"]
    end

    subgraph CELERY["Celery worker<br/>create_agent_app_instance_task"]
        P1["resolve_provisioning_config<br/>（有 app_id + tenant_id + 完整 config）"]
        P2["dify_tool_bridge.resolve_dify_tool_descriptors<br/>→ list[DifyToolDescriptor]"]
        P3["拼进 AGENT_RUNNER_LAUNCH_CONFIG (JSON)"]
    end

    subgraph NODE["Node Agent — aiohttp systemd（control-plane-only）"]
        N0["_attach_heartbeat<br/>create_engine + configure_session_factory"]
        N1["http_surface 新增<br/>POST .../internal/tool-call"]
        N2["_tool_call:<br/>tenant_id=反查 apps.tenant_id<br/>get_agent_tool_runtime（已脱离 db.session）<br/>Tool.invoke"]
        N3["_authenticate_control_plane<br/>Bearer control token"]
    end

    subgraph CTN["容器 — agent_runner :8080"]
        T1["build_options:<br/>@tool + create_sdk_mcp_server('dify_tools')"]
        T2["@tool 回调 → NodeDifyToolInvoker<br/>POST /internal/tool-call"]
        T3["app_id/node_url/role/token<br/>来自 AGENT_RUNTIME_*/AGENT_NODE_* env"]
    end

    DB[("PostgreSQL")]

    C1 --> P1
    P1 --> P2 --> P3
    P3 -.下发 runtime_env（launch config JSON）.-> T1
    N0 -.SessionFactory 直连.- DB
    N2 -.SessionFactory 直连.- DB
    T2 -- "Bearer control token" --> N3 --> N1 --> N2
```

---

## 2. 网络拓扑（零新增通路，复用既有控制面通道）

```mermaid
flowchart LR
    subgraph HOST["部署主机（内网）"]
        CON["Console API :5001"]
        CW["Celery worker"]
        NG["Node Agent<br/>systemd<br/>AGENT_NODE_INTERNAL_URL"]
        PG[("PostgreSQL")]
    end

    subgraph DOCKER_NET["Docker bridge（控制面内部网络）"]
        C["容器 agent_runner :8080<br/>127.0.0.1:随机端口"]
    end

    CON --1. 配置落库（既有）--> PG
    CW --2. ensure 下发 env（既有）--> NG
    CW --3. 描述符解析读 DB（既有 SessionFactory）--> PG
    NG --4. tenant 反查 + 凭证重建（既有直连）--> PG
    C --5. 工具回调（新增端点，复用 Bearer control token）--> NG
    NG --6. Runner ensure（既有）--> C

    C -.AGENT_NODE_CALLBACK_URL + AGENT_RUNTIME_APP_ID + AGENT_NODE_CONTROL_TOKEN-.-> NG
```

**关键结论：网络拓扑零新增。** 容器→Node 的工具回调走的是 `NodeCompletionReporter` 已经走通的那条 `AGENT_NODE_CALLBACK_URL` + Bearer control token 通道，只是多一个 `/internal/tool-call` 端点（与 `/internal/completions` 同款鉴权）。容器 `@tool` 回调需要的 `node_url`/`app_id`/`role`/`token` 全部来自 `agent_runner.build_app` 里已读取的同名 env。

---

## 3. 复杂度分布

```mermaid
flowchart TB
    subgraph NET["网络拓扑：零新增"]
        A1["容器→Node 工具回调 = NodeCompletionReporter 已走通的<br/>AGENT_NODE_CALLBACK_URL + Bearer control token"]
        A2["仅新增一个 /internal/tool-call 端点<br/>（与 /internal/completions 同款鉴权）"]
    end

    subgraph REF["窄 refactor：中低风险"]
        B1["tool_manager.py 的 db.session（仅 BUILT_IN/API 分支 :228/:249/:308）<br/>→ SessionFactory.create_session"]
        B2["PLUGIN/MCP 分支本就不碰 db.session，零改"]
    end

    subgraph RISK["隐藏风险：Tool._invoke 内部"]
        C1["某些工具实现可能隐式依赖 db.session/current_user<br/>→ 需逐类型测试路径跑通"]
    end

    NET --> 复杂度低
    REF --> 复杂度中低
    RISK --> 唯一不确定点
```

---

## 4. 真正新增的两件事

1. **`get_agent_tool_runtime` 窄 refactor**：`tool_manager.py` 四个 provider 分支里只有 BUILT_IN/API 分支用到的 `db.session`（:228/:249/:308）替换为 `SessionFactory.create_session()`；PLUGIN/MCP 分支本就不碰 `db.session`，改动面更小；`Tool.invoke` 的 `session` 本就是普通 ORM `Session`，无需改。
2. **Node 侧 tenant 反查 + 一个 `_tool_call` 端点**：反查用 `SessionFactory.create_session().scalar(select(App.tenant_id).where(App.id == app_id))`，复用 `_attach_heartbeat` 已 `configure_session_factory` 的 engine；新建 `POST .../internal/tool-call`，Bearer control token 鉴权，`get_agent_tool_runtime` + `Tool.invoke`，返回 `{"content":[{"type":"text","text":...}]}`。

## 5. 待拍板：窄 refactor 落法

- **A（直接改 `tool_manager.py` 的 `db.session`）**：保持 `get_agent_tool_runtime` 单一公共签名，桥接层薄而统一，符合 ADR。
- **B（新增 Node 专用执行入口，不碰公共签名）**：更保守，但会重造 provider 分派，违背 ADR「桥接层薄而统一」。

> 当前推荐 A；实现时逐分支核对 `db.session.commit()`（OAuth 刷新分支）语义等价，且不与 Console 现有 `db.session` 路径冲突（二者并存）。

## 6. 落地范围修正（上游实证后新增）

上游证据暴露出一个此前拓扑没覆盖的硬约束：**`ToolEngine.agent_invoke` 强依赖 `Message` 对象**（`fc_agent_runner.py:327` 传的 `message=self.message`，`ToolEngine._create_message_files` 用 `db.engine` 落 `MessageFile`）。Node 侧既没有 `Message` 对象、也没有要落 message 语义的诉求，因此「Node 执行层」能复用的不是 `ToolEngine.agent_invoke`，而是更下层的能用组合。三选一：

| 方案 | 复用 | 代价 | 落地倾向 |
|---|---|---|---|
| **C1：Node 侧直调 `Tool.invoke` + `get_llm_parameters_json_schema`** | 只复用 `ToolManager.get_agent_tool_runtime`（窄 refactor）+ `Tool.invoke` | 丢掉 `ToolEngine` 的 message 落盘与 meta 聚合——但本需求本来就不落 message，首期 BLOB/FILE 也降级 marker | **首选**，最贴合本需求「不落 Conversation/Message」非目标 |
| C2：Node 侧构造最小 `Message`（瞬时、无写）再走 `agent_invoke` | 最接近原版语义 | Node 要造 `Message`/`conversation_id`/`message_id` 假行，引入本不该有的持久化对象 | 除非需对齐 `agent_invoke` 的完整文本语义才选 |
| C3：Node 侧走 `ToolEngine.generic_invoke` | 少一个 `message` 依赖 | 仍要 agent callback + `session` + `user_id`，且其生成器消费语义与 `agent_invoke` 有差异 | 备选 |

> 落码前用 `api/core/tools/tool_engine.py` 与 `api/core/tools/__base/tool.py` 的 `invoke` 签名再核一遍，确认 C1 能否拿到 `prompt/message` 两张 message 的 `plain_text` 而不触 `MessageFile`；若 TID 半程依赖 `tool_engine` 的事件聚合，则退回 C2/C3。