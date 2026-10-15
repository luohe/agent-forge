> 状态: 已确认 | 日期: 2026-10-15

# 节点投放决策

## 关联文档

- 需求来源: [创建 Agent 应用时指定节点](../01-需求池/agent-node-placement.md)
- PRD: [创建 Agent 应用时指定节点](../02-PRD/agent-node-placement.md)
- 扩容决策: [ADR-7](./claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-7扩容以增加-node-为单位不在同一节点地址后挂多个-worker)

## ADR-1：新应用由创建者指定节点，不再自动挑选

### 背景

`PgNodeScheduler` 按 `nodes.updated_at` 取最近注册的在线节点。`AgentNodeScheduler` 能按剩余磁盘百分比挑选，但没有接入创建路径，也不看 CPU、内存和应用名额。多台节点在线时，新实例堆在一台机器上。

### 决策

1. Agent 应用在创建时选定一台节点。预览和已发布共用这台。绑定按应用保存，创建之后只读。
2. 节点用部署配置声明开放的工作区。留空表示所有工作区可用。校验在服务端完成。
3. 一个应用占一个名额，并预留 CPU 2 核、内存 4 GB、可写层 4 GB。数据目录所在文件系统的剩余占比仍须不低于 10%。
4. 已绑定的应用留在原节点。节点不可用时不自动改绑。

### 后果

- 新应用的落点由创建时的选择和资源校验决定，不再由 `PgNodeScheduler` 或 `AgentNodeScheduler` 决定。
- [ADR-7](./claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-7扩容以增加-node-为单位不在同一节点地址后挂多个-worker) 里「调度把新的 App 放到这台」改为本决策的创建时指定。一台节点地址后仍然只跑一个 Node Agent 进程，已绑定应用仍然不拆到另一台。
- [自动落到最近更新节点](../11-系统缺陷/agent-node-scheduler-picks-latest-node.md) 的自动打分修复口径不再执行。
