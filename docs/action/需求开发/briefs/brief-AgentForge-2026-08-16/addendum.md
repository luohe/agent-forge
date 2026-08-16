# Addendum: PRD/TRD 输入清单

> 状态: 评审中 | 日期: 2026-08-16

## 目的

本补充材料用于把产品简报转入后续 PRD/TRD 工作流。它不替代 PRD 或 TRD，只记录下一阶段需要明确的问题、验收口径和技术调查点。

## PRD 输入清单

### 1. 用户故事

- 作为工作区管理员，我希望只在 Dify 模型供应商配置中配置一次 Anthropic API Key，使 AgentForge 自动复用该凭证。
- 作为 Agent 创建者，我希望在 Agent 配置页选择已配置的 Claude 模型，而不需要重复输入 API Key。
- 作为 Agent 创建者，我希望在 Debug / Preview / Run 失败时看到明确原因，例如未配置 Anthropic、模型不存在或凭证不可用。
- 作为本地开发者，我希望配置可写的 Agent workspace root 后，可以顺利创建 Agent 并进入配置页。

### 2. MVP 验收标准

- 配置 `AGENT_WORKSPACE_ROOT` 后，`POST /console/api/agent` 创建成功并进入配置页。
- Dify 已配置 Anthropic Provider 时，Agent 配置页可以选择 Claude 模型。
- Agent snapshot / draft / queue payload 不包含明文 API Key。
- Agent 运行时从 Dify ProviderManager 读取 `anthropic_api_key`。
- 如果 Anthropic Provider 配置了 `anthropic_api_url`，运行时也能传入 Claude SDK / CLI。
- 未配置 Anthropic、模型不存在、凭证缺失时返回可理解错误，不返回裸 500。
- 本地 MVP 阶段前端不隐藏非 Anthropic 模型；运行时不支持时明确报错。

### 3. 产品边界

- 不新增 AgentForge 独立模型凭证配置页。
- 不承诺 OpenAI / Gemini / DeepSeek / 通义等 Provider 可作为 Claude Agent SDK 主模型。
- 不处理普通用户输入 `/v1` 导致 `/v1/v1/messages` 的体验问题。
- Anthropic-compatible proxy provider 后移到能力扩展，不纳入本次 PRD 主线。

### 4. 文案与错误提示

PRD 需明确至少以下错误态：

- 未配置 Anthropic Provider。
- Anthropic Provider 已安装但未配置 API Key。
- 当前 Agent 选择的模型不是 Anthropic/Claude 运行时支持范围。
- Dify ProviderManager 找不到所选 provider/model。
- Claude SDK / CLI 启动失败。
- 本地 workspace root 不可写或未配置。

## TRD 输入清单

### 1. 后端改造点

- `api/core/agent_sdk/credentials.py`
  - 从 `get_anthropic_api_key(tenant_id)` 升级为按 `tenant_id + provider + model` 解析运行时凭证。
  - 返回 `anthropic_api_key` 与可选 `anthropic_api_url`。
  - 复用 ProviderManager / ProviderConfiguration，不直接读表。

- `api/core/agent_sdk/types.py`
  - `SdkExecutionConfig` 增加可选 API URL 字段。

- `api/core/agent_sdk/worker.py`
  - 根据 active config snapshot 的 `model_provider` 和 `model` 获取凭证。
  - 非支持 provider 返回明确 domain error。

- `api/core/agent_sdk/adapter.py`
  - 启动 Claude CLI / SDK 时注入 `ANTHROPIC_API_KEY`。
  - 如配置了 API URL，注入当前 Claude CLI 支持的 base URL 环境变量。

- `api/core/agent_sdk/workspace.py` / 启动配置
  - 本地开发环境必须有可写 `AGENT_WORKSPACE_ROOT`。

### 2. 需要确认的技术问题

- 当前 Claude CLI / Claude Agent SDK 支持的 Anthropic base URL 环境变量名称是什么。
- ProviderConfiguration 中 `get_current_credentials(ModelType.LLM, model)` 对 provider-level 与 model-level credentials 的优先级。
- Anthropic Provider credentials 字段在不同安装/版本下是否稳定为 `anthropic_api_key` / `anthropic_api_url`。
- 非 Anthropic provider 在后端应映射为 400、422 还是业务错误码。
- Agent Debug / Preview / Run 三条链路是否都走同一个 `SdkExecutionConfig` 构造逻辑。

### 3. 测试建议

后端单元测试：

- 从 provider-level credentials 读取 Anthropic key/url。
- 从 model-level credentials 读取 Anthropic key/url。
- 缺少 provider 返回明确错误。
- 缺少 model 返回明确错误。
- 缺少 key 返回明确错误。
- 非 Anthropic provider 在 MVP 阶段返回明确不支持错误。
- `TaskPayload` 不允许携带 API Key。
- Adapter 注入 key/url 到子进程 env。

前端测试：

- Agent 配置页仍显示模型列表。
- 保存模型配置只提交 provider/model/settings。
- 运行失败错误能展示给用户。

集成/手工验证：

- 配置 `AGENT_WORKSPACE_ROOT`。
- 创建 Agent。
- 配置 Anthropic Provider。
- 选择 Claude 模型。
- 运行 Debug/Preview。
- 检查日志和 payload 不包含 API Key。

## 后续路线提醒

Anthropic-compatible proxy provider 已记录在总体规划中。后续若进入设计阶段，应单独定义：

- provider 形态；
- base URL / token / model 映射；
- 兼容性检测；
- 与官方 Anthropic Provider 的关系；
- 对工具调用、streaming、thinking、usage 的兼容风险。
