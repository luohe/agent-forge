---
paths:
  - 'api/controllers/**'
  - 'api/services/**'
  - 'api/core/**'
  - 'api/libs/**'
  - 'api/**/*route*'
  - 'api/**/*controller*'
  - 'api/**/*repository*'
  - 'api/**/*gateway*'
---

# PoEAA 企业应用架构规则

以下规则来自《Patterns of Enterprise Application Architecture》，当你设计 API 路由、Service 层模式或数据访问层时遵循。

完整规则参考：`source/agent-rules-books/patterns-of-enterprise-application-architecture/patterns-of-enterprise-application-architecture.mini.md`

## 核心决策规则

- Route/Controller 是 thin adapter：验证输入 → 调用 Service → 格式化输出，不含业务判断
- Service 层封装一个用例的完整事务边界
- Repository 封装数据访问，返回领域对象而非 ORM 行
- DTO 用于跨层传输，不把内部实体暴露给 API 消费者
- Gateway 封装外部服务调用（Claude SDK/MCP/第三方 API），内部代码不直接依赖外部协议细节
- 选择 Domain Model 模式（领域对象含行为）而非 Transaction Script（过程式脚本）
- Unit of Work 管理事务边界，一个请求一个事务，不跨请求持有连接

## 触发规则

- 当 Route handler 超过 10 行时：业务逻辑应提取到 Service
- 当 Service 直接拼 SQL 时：引入 Repository 抽象
- 当 API 响应含数据库 ID/时间戳格式泄漏时：用 DTO 隔离
- 当外部 API 调用散落在多处时：收敛到 Gateway
