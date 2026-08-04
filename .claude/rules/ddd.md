---
paths:
  - 'api/services/**'
  - 'api/models/**'
  - 'api/core/**'
  - 'api/tasks/**'
  - 'web/**/*.{ts,tsx}'
  - 'cli/src/**'
  - 'packages/**/*.ts'
---

# DDD 领域驱动设计规则

以下规则来自《Domain-Driven Design》，当你设计业务实体、服务层、聚合根或限界上下文时遵循。

完整规则参考：`source/agent-rules-books/domain-driven-design/domain-driven-design.mini.md`

## 核心决策规则

- 用 CONTEXT.md 中的领域术语命名代码，不造技术术语替代业务概念
- 实体由唯一标识定义生命周期，值对象由属性相等性定义
- 聚合根保护内部不变量，外部只能通过根引用聚合内对象
- 每个事务只修改一个聚合，跨聚合用领域事件最终一致
- Repository 只为聚合根提供，不为内部实体单独建 Repository
- Service 封装不属于任何实体/值对象的操作，不把业务逻辑写在 Controller 里
- 限界上下文间通过 Anti-Corruption Layer 隔离，不共享内部模型

## 触发规则

- 当 Agent/Skill/MCP/Rule/Hook 这些核心概念出现时：它们是聚合根，需要明确的生命周期和不变量
- 当发现一个 Service 超过 200 行时：可能混入了多个限界上下文的逻辑，考虑拆分
- 当两个模块共享同一个数据表时：考虑是否应该是各自独立的限界上下文
- 当命名含 Manager/Handler/Processor 时：检查是否可以用更精确的领域动词替代
