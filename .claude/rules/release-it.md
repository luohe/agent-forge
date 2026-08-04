---
paths:
  - 'docker/**'
  - 'docker-compose*'
  - 'docker/nginx/**'
  - 'api/**/*proxy*'
  - 'api/**/*health*'
  - 'api/**/*timeout*'
  - 'api/**/*retry*'
  - 'api/**/*circuit*'
  - 'api/middleware/**'
---

# Release It! 生产稳定性规则

以下规则来自《Release It!》，当你设计部署配置、超时/重试策略、健康检查或生产防护机制时遵循。

完整规则参考：`source/agent-rules-books/release-it/release-it.mini.md`

## 核心决策规则

- 每个外部调用（HTTP/DB/Redis/SDK）必须设置超时，无超时=无限等待=级联故障
- 使用断路器保护下游依赖：closed → open → half-open 三态
- 重试必须配合退避（指数或抖动），无退避的重试 = DDoS 自己
- 设计 Bulkhead 隔离：一个租户的异常不影响其他租户
- 健康检查区分 liveness（进程活着）和 readiness（能接受请求）
- 日志中包含 correlation-id，贯穿请求全链路
- 部署必须支持回滚：数据库 migration 必须向后兼容

## 触发规则

- 当写 HTTP 客户端调用时：确认设置了 timeout + retry + 断路器
- 当写 Docker Compose 时：设置 health_check + restart policy + resource limits
- 当设计队列消费者时：确保消费失败有 dead-letter 处理
- 当多个服务共享 Redis/DB 连接时：设置连接池上限 + 超时
