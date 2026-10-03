# Agent Service API — 基础设施 TRD

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- PRD: [agent-service-api](../02-PRD/agent-service-api.md)
- 后端 TRD: [agent-service-api-backend](./agent-service-api-backend.md)
- 决策记录: [agent-service-api-decisions](../10-决策记录/agent-service-api-decisions.md)

## 概述

保证 blocking 请求能够在默认 1200 秒业务 deadline 内完成，同时避免无限等待；streaming 通过心跳维持连接，但心跳不延长业务 deadline。

## 超时层次

- 业务 Run deadline：`APP_MAX_EXECUTION_TIME`，默认 1200 秒。
- Control Plane → Node → Runner：connect/write/pool 有界；Run stream read timeout 应高于业务 deadline，或不承担业务总 deadline。
- API Server、Nginx/Ingress、负载均衡：超时不得短于业务 deadline 和清理缓冲时间。
- 外部调用方：文档提示其客户端 timeout 必须与所选模式匹配。

## Node 控制面鉴权

- Node HTTP 除 `GET /health` 外统一要求 `Authorization: Bearer <AGENT_NODE_CONTROL_TOKEN>`，并在路由处理、资源标识解析和请求体读取之前完成常量时间校验。
- `AGENT_NODE_CONTROL_TOKEN` 只用于 Control Plane 到 Node。Runner credential 由 Node 按 instance/generation 生成并仅用于 Node 到目标 Runner，不是部署级配置；completion callback 在专用反向凭据可用前保持关闭。
- 配置不提供可用默认值：Node 启动时为空则立即失败，Control Plane 首次构造 Node transport 时为空也立即失败。开发脚本可显式注入固定测试/本地令牌，生产环境必须注入独立强随机值。

## 资源与容量

- Run subscription 使用有界队列。
- HTTP 断连立即关闭订阅和上游连接；streaming 默认不停止正在执行的 Run。
- Blocking deadline 到达时定向停止 Run，并有界等待终态后清理。
- App 并发槽在 blocking 返回、streaming EOF/断连、异常和启动失败时幂等释放。

## 修改清单

| 文件/配置 | 变更 |
|---|---|
| Node HTTP transport | 支持 Run stream 的可配置 read timeout |
| Docker/Nginx 示例 | 校验并记录不短于 1200 秒的配置要求 |
| 测试与发布文档 | 增加长请求、断连和资源释放验收 |

## 验证方式

使用缩短的测试 deadline 验证 timeout 与 targeted Stop；部署验收核对 API Server、Nginx/Ingress 和外部 LB 的有效超时。
