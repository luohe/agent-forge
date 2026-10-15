> 状态: 新建 | 严重度: 中 | 日期: 2026-10-02 | 处置方向: 2026-10-15 改为创建时指定节点，不按自动打分修复

# 多台 Agent node 在线时，新实例总是落到最近更新的一台

## 关联

- 契约: [Claude Agent SDK 迁移后端方案](../03-TRD/claude-agent-sdk-client-migration-backend.md)（`AgentNodeScheduler.pick_node()`：按磁盘、活跃应用数、CPU/内存打分；低于 10% 或 20 GB 不分配；绑定后不迁移）
- 节点保护: [迁移基础设施方案](../03-TRD/claude-agent-sdk-client-migration-infra.md)（剩余空间 < 10% 或 < 20 GB 不分配新应用）
- 发现于讨论: [Agent Node 内嵌模型代理](../01-需求池/agent-model-gateway.md)（单 node 32 路模型流上限是否随应用数量不够用）
- 代码位置:
  - 实际选用: `api/tasks/create_agent_app_instance_task.py` 中 `build_provisioning_instance_service` 装配 `PgNodeScheduler`
  - 错误选择: `api/services/agent_node_scheduler.py` `PgNodeScheduler.pick_node`（`updated_at` 降序取第一条在线 node）
  - 已实现但未接入: `api/services/agent_node_scheduler.py` `AgentNodeScheduler.pick_node`
  - 心跳水位: `api/core/agent_sdk/adapters/redis_runtime_state.py` `NodeResource`（`disk_free_pct`、`disk_free_gb`、`cpu_pct`、`mem_pct`、`active_apps`）

## 现象

只有一台在线 Agent node 时，新实例会落到这台 node，行为正确。

两台及以上 node 同时在线时，创建实例仍只选 `nodes.updated_at` 最新的那一台。后启动或最近心跳的 node 会持续接收新实例，其余在线 node 空闲。磁盘已低于保护线的 node，只要它是最近更新的，仍会被选中。实例一旦绑定就留在原 node，配置重建也不会改绑。

## 根因（已确认）

创建实例走 `PgNodeScheduler.pick_node`：`status == online` 后按 `updated_at` 降序取一条。该类注释写明，Console API 是同步栈，因此没有读 Redis 水位，多节点均衡留到以后。

`AgentNodeScheduler` 已实现并有单测，但 `build_provisioning_instance_service` 没有使用它。当前实现只排除剩余磁盘百分比低于 10% 的 node，再取 `disk_free_pct` 最高的一台；没有使用 `active_apps`、`cpu_pct`、`mem_pct`，也没有 20 GB 下限。

## 影响面

- 单 node 部署不受影响。
- 多 node 时新实例堆在一台机器上。该 node 的容器数量、磁盘和模型代理并发（默认每 node 32 路在途流）先耗尽，其他 node 不分担。
- 磁盘保护线在这条创建路径上不生效。
- 不涉及跨租户越权或凭据泄漏。已绑定实例不会被自动迁走。

## 处置

不再按自动打分修复。创建时由操作者指定节点，资源校验和已有应用的处理见 [创建 Agent 应用时指定节点](../02-PRD/agent-node-placement.md)。`refresh_config` 对已有可服务实例走 `node_recreate`，沿用行上的 `node_id`，不重新 `pick_node`。

以下是原先的自动调度设想，保留作对照，不实施：

先记录，暂不改代码。改动面小：只换创建实例时的调度器。

不能把 `PgNodeScheduler` 直接换成 `AgentNodeScheduler`。创建任务跑在同步 Celery worker 里，而 `RedisRuntimeState.get_online_nodes` 是异步方法。修复时要为同一批心跳键补同步读取。现成打分也不够，需要在同一次选择里补上活跃应用数、CPU、内存和 20 GB 下限。

修好后，Redis 心跳缺失时新实例返回 409，即使 `nodes` 表里该 node 仍是 online。这是方案里的降级。单 node 本地只要心跳仍在写 `NodeResource`，就不会因此创建失败。

修复口径：

- 只在创建时选择 node。用同步 Redis 客户端读取心跳；心跳过期的 node 不参与。
- 剩余磁盘低于总量 10% 或低于 20 GB 的 node 不分配。没有合格 node 时保持 `NoAvailableNode`（409）。
- 在合格 node 中按 `active_apps` 更少、内存和 CPU 更空来排。不要用 32 路在途模型流做放置依据。
- 绑定后不因负载变化迁移。配置重建留在原 node。只有原 node 下线时才重新挑选。
