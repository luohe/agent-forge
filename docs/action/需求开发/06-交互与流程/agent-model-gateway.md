# Agent 多模型统一网关交互与流程

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 接口契约: [Agent 多模型统一网关 API](../05-接口与数据契约/agent-model-gateway-api.md)
- 决策记录: [Agent 多模型统一网关决策](../10-决策记录/agent-model-gateway-decisions.md)

## 1. 配置与发布

```mermaid
sequenceDiagram
    participant E as 编辑者
    participant C as AgentForge Control Plane
    participant D as Dify Model Control Plane
    participant G as Gateway Policy

    E->>C: 选择 Runtime 与模型
    C->>D: 查询租户模型、状态和凭据引用
    D-->>C: canonical provider/model metadata
    C->>G: 查询兼容等级与投影状态
    G-->>C: compatibility + logical model
    C-->>E: 可选/实验/不可用状态
    E->>C: 发布
    C->>C: 再校验 ACL、凭据、兼容门禁
    C-->>E: 发布成功或明确阻塞原因
```

## 2. Runtime 首次启动

```mermaid
sequenceDiagram
    participant C as Control Plane
    participant N as Node Agent
    participant R as Agent Container
    participant G as Model Gateway

    C->>C: 从可信 owner chain 解析 RuntimeIdentity
    C->>C: 签发短期 scoped token
    C->>N: ensure(app, role, model, gateway URL, token)
    N->>R: 创建/刷新容器
    Note over R: 无 Provider 长期凭据
    R->>G: 使用短期 token 发起模型请求
    G-->>R: 鉴权成功或稳定拒绝
```

## 3. Claude 调用

```mermaid
sequenceDiagram
    participant R as Claude Agent SDK
    participant G as AgentForge Gateway
    participant L as LiteLLM
    participant P as Provider

    R->>G: POST /v1/messages + Bearer token
    G->>G: 验证 token、identity、model ACL
    G->>L: Anthropic Messages + logical model context
    L->>P: 转换/路由 Provider 请求
    P-->>L: stream
    L-->>G: Anthropic SSE
    G-->>R: 无缓冲透传 SSE
    G->>G: 记录 usage/route/audit metadata
```

异常规则：token 或 ACL 失败在转发前返回；Provider 错误按 Anthropic 协议尽量原样透传；Gateway 不可用时不得使用容器内旧 key 绕过。

## 4. Codex 调用

```mermaid
sequenceDiagram
    participant R as Codex
    participant G as AgentForge Gateway
    participant L as LiteLLM
    participant P as Provider

    R->>G: POST /v1/responses + Bearer token
    G->>G: 验证 token、identity、model ACL
    G->>L: Responses request
    L->>P: 转换/路由
    P-->>L: response/tool/reasoning stream
    L-->>G: Responses SSE
    G-->>R: 保序透传
```

若使用 `previous_response_id`，Gateway/LiteLLM 必须恢复原 deployment affinity；不匹配 identity 时按 404 拒绝。

## 5. 凭据轮换

```mermaid
sequenceDiagram
    participant A as Workspace 管理员
    participant D as Dify Credential Store
    participant S as Projection Service
    participant L as LiteLLM
    participant R as Running Agent

    A->>D: 更新/切换 Provider credential
    D->>S: 触发配置版本变化
    S->>L: 幂等更新 deployment secret reference
    L-->>S: 新版本 ready
    S->>S: 更新 policy/projection status
    R->>L: 下一次请求经 Gateway 调用
    Note over R: 无需重建容器或接收新长期 key
```

投影失败时旧版本是否短暂保留由发布策略控制；不得出现部分更新后静默路由未知凭据。

## 6. Provider/模型失效

触发：Provider 卸载、模型禁用、凭据删除或兼容等级降级。

```text
控制面事件
→ 标记逻辑模型不可发布/不可新调用
→ 更新 policy version
→ 禁用或排空 LiteLLM deployment
→ 新请求拒绝
→ 已发布 Agent 显示阻塞状态和修复入口
```

## 7. Fallback

```text
请求逻辑模型
→ 选择同模型首选 deployment
→ retry budget 内重试
→ 当前优先级失败，尝试下一同模型 deployment
→ 再次检查 token model ACL
→ 如策略显式允许，进入跨模型 fallback
→ 记录 requested/served model 和原因
```

存在未完成 tool call、thinking signature 不可迁移或 context window 不兼容时，不执行跨模型 fallback。

## 8. 后续 Guardrail 插入点

本期以下步骤均为 no-op，不调用 Moderation：

```text
请求 → Input Guardrail → Agent Runtime
Agent 输出 → Output Guardrail → 调用方
工具调用/结果 → 可选 Tool Guardrail
```

后续接入时由统一 `ContentSafetyPort` 返回 `allow/block/redact/replace`。流式输出可选择逐块、句段缓冲或完整响应审核；被阻断、脱敏或替换时通过中性安全事件和明确终态通知调用方。

## 9. Token 过期与续签

- 新请求发现 token 过期时返回 401，不把 Provider 认证错误伪装成业务错误。
- 续签由控制面或受信 Node 通道发起，重新验证 App、generation、发布和模型授权。
- Agent 本身不能请求扩大模型集合或延长到无限期。
- 撤销后正在进行的流是否中断由策略决定；新请求必须立即拒绝。
