> 状态: 已确认 | 日期: 2026-10-07

# Dify 工具回传鉴权 — 复用 Runner token（A1 + B2）

## 关联文档

- 相关决策: [Dify 工具桥接 — 通道选型与接入决策](./agent-tool-bridge-decisions.md)（工具回传通道的选型源头）
- 相关决策: [Agent 模型网关 — 信任边界](./agent-model-gateway-decisions.md)（control/runner token 分层边界）
- 架构设计: [agent-tool-bridge-topology](../04-架构设计/agent-tool-bridge-topology.md)
- TRD: [agent-tool-bridge-backend](../03-TRD/agent-tool-bridge-backend.md)

---

## 背景

`agent-tool-bridge` 落地后发现端到端断链：工具描述符（`dify_tools`）已成功注入容器的 `AGENT_RUNNER_LAUNCH_CONFIG`，但 Claude Agent 侧仍拿不到工具（AI 回答「没有 json 工具」）。定位到根因是一条尚未接线的出站回传凭据。

工具执行真正落在 **Node 后端进程**（`http_surface._tool_call`：反查 tenant → `get_agent_tool_runtime` 解凭证 → `Tool.invoke`），容器里的 `@tool` 回调只是「远程调用桩」，须把调用回传到 Node `:8100/internal/tool-call`。这条跨进程敏感调用必须鉴权，但：

- 容器的 `NodeDifyToolInvoker` / `NodeCompletionReporter` 读的是 `AGENT_NODE_CALLBACK_URL` + `AGENT_NODE_CONTROL_TOKEN` 两个 env；
- `DockerAppRuntime._environment()` 却刻意**不注入**这两个 env（注释 + 测试断言 `AGENT_NODE_CALLBACK_URL not in env`），因 control token 权限高、绝不可进容器（见 `agent-model-gateway` 的信任边界）；
- 于是 `dify_tool_invoker=None` → `build_options` 里 `if request.dify_tools and dify_invoker is not None` 为假 → MCP server 不构建。

即「既不敢注入 control token，又没造出替代凭据」的悬空状态。完成回调（`/internal/completions`）和工具回传（`/internal/tool-call`）两条内线同样断着。

## 决策

### 决策 A：出站凭据 = A1 —— 复用已签发的 `AGENT_RUNNER_TOKEN`，不新增第三个 token

容器出站回传（工具回传 + 完成回调 + 附件回传）直接使用 `RunnerTokenStore` 已按 instance/generation 签发、注入容器的同一个 `AGENT_RUNNER_TOKEN` 值。

**否决 A2（回传再签专用值）**，理由：

1. **撤销周期无法独立**。回传通道的生命周期与 runner token 完全同生共死（容器存续期），「独立撤销回传 token 但保留 runner token」在语义上自相矛盾。A2 宣称的「可独立撤销」是伪优势。
2. **多一个值 = 多一个对账面但零安全收益**。签发两次、撤销两次、重启清理两次；而攻击者一旦进容器，两个值都在同一进程同一 `env` 里，难度无差。
3. **威胁模型不变**。真正的威胁是「非本容器伪造调用」，不是「容器内两方向互越权」。A1 用 `RunnerTokenStore` 按 instance/generation 精确校验「这个 token 属于哪个 instance」，A2 做不到比这更多。

### 决策 B：鉴权 = B2 —— 「新增」runner-token 鉴权，而非「替换」control-token 通道

`/internal/tool-call` 与 `/internal/completions` 增加一个「按 `RunnerTokenStore` 校验 runner token」的鉴权，作为容器出站专用；**保留**现有 `_authenticate_control_plane`（control token）不变。

**否决 B1（替换）**，理由：Control token 仍须可调 Node 控制面（注册/heartbeat/容器生命周期）。把两条内线鉴权替换成 runner token，会丢失控制面通过 control token 触达这些路径的能力，且不必要地改变既有契约。

**选择 B2 的分层边界**：control token = 控制面（API/Worker → Node），runner token = 容器面（容器 ↔ Node）。这正符合 `agent-model-gateway` 的「control token 不进容器、Runner 面专用」边界，且 tool-call / completions 两条内线统一用同一回传凭据，一次补齐。

## 后果

### 正面

- 零新增 token 类型、零新增 token 值：复用已有 `RunnerTokenStore` 的双向等价（容器用它验 Node inbound，Node 用它验容器 outbound）。
- Node 侧可精确认出「这个 token 属于哪个 instance/generation」，比部署级 control token 更细。
- 一次补齐 tool-call 与 completions 两条断线，不引入第三套机制。

### 实现落点（已核验）

- 注入侧 `DockerAppRuntime._environment()`：补注入 `AGENT_NODE_CALLBACK_URL`（用已存未用的 `self._node_callback_url` 字段）+ 出站凭据（复用注入容器的 `AGENT_RUNNER_TOKEN` 值）。
- 校验侧 `http_surface`：`create_node_app` 增加 `runner_tokens` 参数，`/internal/tool-call` 与 `/internal/completions` 改走「runner token 鉴权」；`agent_node.py:99` 已创建的 `RunnerTokenStore` 实例传入 `create_node_app`。

### 负面 / 风险

- 「同一 `AGENT_RUNNER_TOKEN` 双向」在语义上把「Node 入容器」与「容器出 Node」合到一个值。若未来需要方向级独立撤销/审计，须回退到 A2（本决策已显式否决，视为不必要）。
- 需新增/更新测试：`test_docker_app_runtime.py` 里 `AGENT_NODE_CALLBACK_URL not in env` 的断言须反转为「注入」，并新增 runner-token 鉴权的负向用例。

## 待关联目标

- 落地完成后，在 `agent-tool-bridge-topology.md` 补充鉴权通道的最终形态（原「复用 control token」的描述须更正为「复用 runner token」）。