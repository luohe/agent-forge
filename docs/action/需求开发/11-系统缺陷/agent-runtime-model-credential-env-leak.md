> 状态: 新建 | 严重度: 高 | 日期: 2026-09-05

# Agent Runner 容器把大模型端点凭证注入环境变量，容器内 agent 可用 bash `env` 直接读出

## 关联

- 发现于需求: [agent-config-injection](../01-需求池/agent-config-injection.md)（per-agent 模型/key 通过 runtime_env 注入容器）
- 修复需求: [agent-model-gateway](../01-需求池/agent-model-gateway.md)
- 方案决策: [agent-model-gateway-decisions](../10-决策记录/agent-model-gateway-decisions.md)
- 测试验收: [agent-model-gateway](../08-测试验收/agent-model-gateway.md)
- 相关背景: commit `edf91340`（Agent 接入任意 Anthropic 兼容插件模型）——每 agent 的 base_url/key 就是从这里进入 runtime_env
- 修复前历史位置（commit `edf91340`）:
  - 凭证注入点: `api/core/agent_sdk/adapters/docker_app_runtime.py:164-196`（当时 `_environment` 合并 `provider_env` 与 `runtime_env`）
  - 传入容器: `api/core/agent_sdk/adapters/docker_app_runtime.py:150`（当时把该环境传入容器）
- 当前代码位置（行号随代码演进，以符号为准）:
  - Runner token 按 instance/generation 签发: `api/core/agent_sdk/adapters/docker_app_runtime.py:146`
  - 容器环境构造: `api/core/agent_sdk/adapters/docker_app_runtime.py:250-294`
  - Provider key/auth/base URL 拒绝进入 `runtime_env`: `api/core/agent_sdk/adapters/docker_app_runtime.py:289-293`

## 现象

Agent Runner 容器内运行的 agent 拥有 bash 工具，执行 `env`（或读 `/proc/self/environ`、`printenv ANTHROPIC_API_KEY`）即可直接看到注入的大模型端点凭证：

- `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN`（x-api-key 或 bearer）
- `ANTHROPIC_BASE_URL`（端点地址）

即模型侧的密钥/端点对容器内的 agent 会话完全可见，agent（或被诱导的提示词）能把它读出并外带。

## 根因（已确认）

修复前，模型端点凭证从数据库查询取出后，经当时的 `_environment`（历史 `docker_app_runtime.py:164`）合并进 `runtime_env`/`provider_env`，整份作为容器 `environment` 交给 Docker（历史 `:150`）。凭证以明文环境变量存在于容器进程，而 agent 的 Bash 工具与该进程共享环境，`env` 天然可读。当前实现已在 `_environment`（当前约 `:250-294`）拒绝 Provider key/auth/base URL，并改由 Node 内嵌模型代理解析凭据；本段保留为修复前根因记录。

这是「DB 里的凭证经 env 注入到 agent 有完全读权限的执行环境里」的设计层暴露，不是偶发。

## 影响面

- **安全洞 / 凭证泄露**：从 DB 查出、经 env 注入的大模型端点 key 与 base_url，对容器内 agent 完全可读。
- 触发门槛低：任何能让 agent 执行一条 shell 的路径（正常 bash 工具、或提示词注入）即可读出并外带。

## 处置

先记录，暂不改代码。可选方向（修复时再评估）：

- 不把模型凭证以环境变量交给容器，改由容器内 Runner 通过受控通道（platform token 换取、代理转发到模型端点）取用，凭证不落到 agent 可读的进程环境。
- 或在 Runner 启动读取凭证后从环境中擦除（unset），使 agent 会话开始时 `env` 已无凭证——需确认 SDK/CLI 不再二次读取。
- 明确 `provider_env` 是否含共享凭证；若含，优先收敛为 per-agent 独立凭证，避免一次泄露波及整节点。

## 已立项方向（2026-09-17）

已通过 [agent-model-gateway](../01-需求池/agent-model-gateway.md) 立项并进入实现：Agent Node 同进程启动不发布公网端口的模型 listener，按专用 network 来源身份、Docker 标签与数据库 owner chain 校验请求；Provider 通过可扩展 adapter 调用，当前 Anthropic adapter 直接依赖 Node 进程内 LiteLLM，不部署独立服务。容器仅持代理地址、逻辑模型名和无权限占位认证值，不持有 Provider secret，也不引入第二套 Gateway token。缺陷保持未关闭，直到真实容器负向测试证明 `env`、`/proc/self/environ`、Bash、MCP、插件、workspace、inspect 和日志均无法取得长期凭据，并完成 shared bridge 跨容器隔离验证。
