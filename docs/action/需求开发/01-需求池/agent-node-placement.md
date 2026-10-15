> 状态: 已确认 | 日期: 2026-10-15

# 创建 Agent 应用时指定节点

## 关联文档

- 总体路线: [AgentForge 开发路线图](../00-总体规划/roadmap.md)
- PRD: [创建 Agent 应用时指定节点](../02-PRD/agent-node-placement.md)
- 决策记录: [节点投放决策](../10-决策记录/agent-node-placement-decisions.md)
- 运行时架构: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 被本需求替代的自动调度口径: [多台 Agent node 在线时，新实例总是落到最近更新的一台](../11-系统缺陷/agent-node-scheduler-picks-latest-node.md)

## 一句话需求

创建 Agent 应用时由操作者选定一台已注册、本工作区可用且资源够用的 Agent Node。预览和已发布都落在这台机器上，不再按最近注册的在线节点自动挑选。

## 优先级

P1，待实施。

## 背景

创建应用本身不选机器。第一次预览或发布才建实例，`PgNodeScheduler` 在 `nodes` 表里取 `status=online`、`updated_at` 最新的一台。心跳写在 Redis，约 10 秒一次、30 秒过期；`updated_at` 只在节点启动注册时刷新。落点跟的是最近注册的在线节点，磁盘、CPU、内存和名额都不参与。预览和已发布是两条实例，各挑一次，可能不在同一台。选定之后不会再换。

多节点时新应用会堆在同一台机器上，资源不可控。
