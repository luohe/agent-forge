---
paths:
  - 'api/migrations/**'
  - 'api/models/**'
  - 'api/services/**'
  - 'api/tasks/**'
  - 'api/**/*queue*'
  - 'docs/action/**'
  - '**/*schema*'
  - '**/*migration*'
---

# DDIA 数据设计规则

以下规则来自《Designing Data-Intensive Applications》，当你设计数据库表、编写 Migration、设计队列或处理数据一致性时遵循。

完整规则参考：`source/agent-rules-books/designing-data-intensive-applications/designing-data-intensive-applications.mini.md`

## 核心决策规则

- 为每个数据模型选择最适合查询模式的存储引擎和数据结构，而非默认关系型
- 区分读密集与写密集路径，分别优化
- 明确每个操作的一致性需求（强一致/最终一致/因果一致），不做过度承诺
- 设计 Schema 时考虑演化：向前兼容（旧代码读新数据）和向后兼容（新代码读旧数据）
- 数据分区按查询模式选择分区键，避免热点
- 使用幂等操作设计，确保重试安全
- 事件驱动架构中，日志为权威数据源，派生视图可重建
- 事务边界最小化，避免跨服务分布式事务

## 触发规则

- 当设计新表时：先明确读写比例和查询模式，再选索引策略
- 当引入缓存时：明确失效策略（TTL/事件驱动），不缓存本应一致的数据
- 当设计消息队列时：区分 at-least-once 和 exactly-once 语义需求
- 当设计 API 分页时：使用 cursor-based 分页而非 offset
