# Agent 多模型统一网关测试验收

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 接口契约: [Agent 多模型统一网关 API](../05-接口与数据契约/agent-model-gateway-api.md)
- 任务拆解: [Agent 多模型统一网关任务拆解](../07-任务拆解与排期/agent-model-gateway.md)

## 1. P0 自动化验收

### 身份与授权

- token 签名、issuer、audience、时效、JTI 和 policy version 校验。
- Tenant A token 无法调用 Tenant B 模型。
- App A token 无法用于 App B。
- Claude token 无法调用仅授权给 Codex 的模型，反之亦然。
- 空模型集合不等于全部模型。
- Runtime token 无法访问管理 API。
-模型禁用、App 删除、generation 过期和发布撤销后请求拒绝。

### 凭据隔离

在真实 Agent 容器内验证以下位置均不存在长期 Provider key：

- `env`、`printenv`；
- `/proc/self/environ`；
- Bash 子进程；
- MCP/插件子进程；
- workspace 与 Claude 配置目录；
-容器 inspect；
- Node/Runner/Gateway 日志和异常；
- ensure/recreate HTTP payload；
- config fingerprint、labels、metrics 和 traces。

容器中仅允许出现短期 scoped token。

### 配置投影

- Provider 级和 Model 级 credential 均能正确投影。
-凭据切换/轮换后新请求使用新版本，不重建 Agent 容器。
-投影失败不会产生半配置 deployment。
-投影可从 Dify 控制面幂等重建。
-删除或禁用 Provider 后新请求拒绝。

## 2. Claude Agent SDK 真实链路

- `/v1/messages` 非流式与 SSE 流式成功。
-多轮消息和基础 tool use/tool result 成功。
-并行/流式工具调用按候选模型能力验证。
-thinking/reasoning block 和 signature 跨轮保持。
- `system`、tools、message block 未被重排。
- prompt cache read/write token 可观察。
- context management、structured output 按兼容矩阵执行。
-模拟长 thinking，ping 不被吞掉且流不被代理超时中止。
-注入未知 `anthropic-beta` 时 Gateway 不因固定 allowlist 删除。
-能力拒绝错误体保持 Runtime 可识别格式。
- P1：`count_tokens` 精确；模型发现只返回授权模型且 3 秒内完成。

## 3. Codex 真实链路

- 使用 `wire_api="responses"` 完成基础任务。
- SSE text delta、tool/function arguments 和终态顺序正确。
-完成读取文件、修改文件和运行测试的 Agent 闭环。
- 429/5xx/timeout 时 retry/fallback 符合总预算。
- P1：`previous_response_id` 固定到原 deployment。
- P1：跨 credential reasoning item 不出现 encrypted content affinity 错误。
- Response ID 不能跨 tenant/app/runtime 读取、继续或删除。

## 4. 路由与故障

- 同逻辑模型多个 deployment 正常分流。
-首选 deployment 故障后按 order 切换。
- fallback 不访问 token ACL 外模型。
-跨模型 fallback 默认关闭。
- Gateway/LiteLLM/Redis/DB/Provider 各类故障均产生稳定、可观测且不泄密的错误。
-双层 retry 总次数有界，不造成请求风暴。

## 5. 可观测性

- 可按 tenant/app/session/run/runtime 关联一次请求。
-同时记录 requested model 与 served model。
- token、成本、TTFT、总耗时、retry/fallback 可查询。
-默认日志不保存完整 prompt、response、tool 参数和文件内容。
-所有 credential/token 字段均脱敏或只保存 hash。

## 6. Guardrail 扩展边界验收

本期只验证扩展性，不执行真实 Moderation：

- `ContentSafetyPort` 可用 no-op adapter 替换，不影响 Agent 主链。
- input/output/tool stage 和 `allow/block/redact/replace` 中性决策可序列化。
-流式 transport 能容纳未来安全事件和有限缓冲，不把未知事件视为协议错误。
-业务核心不 import Dify Moderation、LiteLLM Guardrails 或第三方安全 SDK。
-现有实时流行为在 no-op adapter 下无回归。

## 7. 性能与高可用

-多副本共享限流和 affinity，无明显超发或状态漂移。
-单 Gateway/LiteLLM 实例退出后新请求由其他副本接管。
-流式响应不被 Nginx/Ingress 缓冲。
-长流断开后连接、订阅和并发额度释放。
-压测覆盖长流、长 thinking、并行子 Agent、大量短请求。

## 8. 升级门禁

以下任一版本变化都必须重跑兼容矩阵：

- LiteLLM；
- Claude Agent SDK/CLI；
- Codex CLI；
- Provider API 或目标模型版本。

未验证组合保持 `UNSUPPORTED` 或 Preview，不进入默认生产路由。

## 9. 发布退出标准

- P0 自动化测试通过。
- Claude 与 Codex 至少各一个生产候选模型完成真实链路。
-安全测试证明长期 Provider key 不进入 Agent 容器。
-双副本、故障、流式超时和回滚演练通过。
-兼容矩阵、配置版本和验证证据可追溯。
