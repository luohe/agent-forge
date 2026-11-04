> 状态: 已确认 | 日期: 2026-11-03

# Agent Workspace 灾难备份(冷快照至对象存储)

## 关联文档

- 需求来源: [agent-workspace-backup](../01-需求池/agent-workspace-backup.md)
- 选型 ADR: [agent-workspace-backup-decisions](../10-决策记录/agent-workspace-backup-decisions.md)
- TRD: [后端](../03-TRD/agent-workspace-backup-backend.md) / [前端](../03-TRD/agent-workspace-backup-frontend.md)
- 上游约束: [App 运行时架构决策](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)(ADR-1 会话本地文件化 / ADR-2 节点绑定不迁移)
- 节点投放: [agent-node-placement](../02-PRD/agent-node-placement.md)
- 相邻能力: [agent-workspace-files](../02-PRD/agent-workspace-files.md)

## 相关决策

- [ADR: Workspace 持久化方向选型(方向 A: 节点本地主存 + 定期快照至京东云 OSS)](../10-决策记录/agent-workspace-backup-decisions.md)

## 产品问题

每个 App 的用户产物(`workspace/`)和会话正文(`claude/`)只存在于绑定节点的一块本地磁盘上。节点磁盘损坏即永久丢失,平台没有任何恢复手段。这是 ADR-1/ADR-2 明确的"第一期接受"风险,需要用离线冷备补齐——不回到对象存储在线写(ADR-1 已证错),也不做跨节点自动迁移(ADR-2 已否定)。

## 用户故事

1. 作为 App 拥有者,我在 App 详情的"备份与恢复"面板能看到最近一次成功备份的时间;节点磁盘损坏、运维重建节点后,我可以从快照列表选一个时间点手动恢复 App。
2. 作为运维,我在 agent_node 部署 env 里打开备份开关、调整快照间隔与保留策略;备份运行状况能从节点日志看到。
3. 作为 Runner 与 Claude Agent SDK,对快照/恢复完全无感知:文件路径、POSIX 语义、权限位不变。

## 功能需求

### FR-1 节点周期快照

`agent_node` 内建后台快照任务,对 `${AGENT_NODE_APPS_ROOT}/{runtime_role}/{app_id}/` 下的 `claude/` 与 `workspace/` 两个子目录打一个 tar 归档(zstd 压缩),上传到对象存储:

```text
agent-workspace-backup/{node_id}/{app_id}/{runtime_role}/{yyyyMMdd-HHmmss}.tar.zst
```

- `runtime_role` 覆盖 `preview` 与 `published` 两态,同一 App 的两个 role 各自独立快照、独立前缀(物理隔离保持)。
- 归档只含 `claude/` 与 `workspace/`;不备份 `attachments/`(临时载具,生命周期短)、`runtime/`(容器临时层)。
- 上传凭证复用部署侧既有 `JDCLOUD_OSS_*` 环境变量;备份不经 `ext_storage` 门面(租户文件存储抽象),备份是平台基础设施行为。
- 上传目标对象存储本期固定为京东云 OSS;主存储 `STORAGE_TYPE` 是 `opendal`/`local` 时同样可启用(备份独立于主存储),只要 `JDCLOUD_OSS_*` 齐备。
- 默认快照间隔 3600 秒;具备启动即一次快照与到点快照两种触发;每个 `{app_id}/{role}` 同一时刻只允许一份在途快照(节点本地互斥)。
- 快照失败不中断节点其他职责:记错误日志,下个周期重试,不做失败队列。
- 备份开关默认关闭(`AGENT_NODE_WORKSPACE_BACKUP_ENABLED=false`),未配置凭证时即使打开也进入"配置缺失,禁用并告警日志"状态。

### FR-2 保留与清理

- 每个 `{app_id}/{role}` 前缀按时间倒序保留最近 `AGENT_NODE_WORKSPACE_BACKUP_RETAIN_COUNT` 份(默认 24)。
- 超过 `AGENT_NODE_WORKSPACE_BACKUP_RETENTION_DAYS` 天(默认 7)的快照一律删除。
- 清理由快照任务同循环完成;清理失败记日志不阻塞快照。

### FR-3 快照列表

Console API 展示某 App 某 role 的可用快照:

```text
GET /console/api/agent/<agent_id>/<role>/workspace/backup/snapshots
```

- 控制面用自己的 `JDCLOUD_OSS_*` 环境凭证直接 list 该 App 前缀,不经 Node Agent(降低对节点在线的依赖;列表就是对象列举)。
- 控制面未配置 `JDCLOUD_OSS_*` 时返回 `enabled=false` + 空列表,前端按"未配置备份"呈现,不报错。
- 响应字段:`snapshot_key`、`time`、`size_bytes`。时间从 key 时间戳段解析,不做索引表。

### FR-4 手动恢复

用户在快照列表中选一份,显式确认后触发恢复:

```text
POST /console/api/agent/<agent_id>/<role>/workspace/backup/restore
body: { snapshot_key }
```

- 校验链:当前账号对该 App 有编辑权限;tenant/app/role 归属正确;`snapshot_key` 必须以 `agent-workspace-backup/{节点绑定 node_id}/{app_id}/{role}/` 为前缀(跨 App / 跨 role 的 key 一律拒绝)。
- 前置状态:该 role 的 App 容器处于 stopped;运行中拒绝并提示先停止(409)。恢复期间不允许启动。
- Console 经既有内网通道调用 Node Agent 的恢复接口(同节点绑定);Node Agent 从 OSS 下载归档、解到临时目录、执行截断修复(FR-5)、原子替换 `workspace/` 与 `claude/`、返回结果。
- 恢复执行按同步请求处理:MVP 接受单个请求最长 10 分钟的同步窗口,前端 loading 展示。超时按失败处理,但节点侧不得中断已开始的原子替换(替换要么完成要么回滚)。
- 恢复完成后,前端提示用户该 role 的工作区已回到所选时间点,需重新打开/刷新会话。

### FR-5 截断修复(MVP 一致性口径)

- 接受"快照时刻 Claude Code 正在 append transcript"可能造成归档内 JSONL 末行残缺。
- Node Agent 解包后,对 `claude/` 下所有 `*.jsonl` 逐文件检查末行:末段不是合法 JSON 就按"最近的完整行"截掉残尾。
- 被截断的文件清单写入恢复响应,Console 透传到前端被记录(日志/提示级别即可)。

### FR-6 前端"备份与恢复"面板

- 在 App 详情的 Preview 与 Published 两个 surface 各提供入口,共用组件按 role 调参。
- 面板内容:最近一次快照时间、快照列表(时间倒序、大小)、单选 + "从此快照恢复"按钮。
- 恢复按钮带二次确认("将覆盖当前 Workspace 与全部会话历史,且不可逆")、恢复中 loading(不可重复点)、完成/失败提示。
- 控制面未配置凭证时,面板呈现"未启用备份"文案,不展示错误堆栈。

## 不做

- 不做实时流式 transcript 备份(ADR-1 证错的对象存储在线写)。
- 不做自动恢复、自动 failover、跨节点迁移(ADR-2)。
- 不做快照/恢复的调度策略 CRUD 界面:策略纯 env 管理。
- 不做备份 `attachments/`、`runtime/`、容器镜像层。
- 不做非京东云 OSS 的其他备份对象存储后端;多后端需求另行立项。
- 不做快照加密的应用层实现:依赖 bucket 服务端加密与凭证 scope;应用层加密另行立项。
- Console 不经 Node Agent 中转拉快照列表;也不需要为此给 Node Agent 新增查询 API。

## 验收标准

1. 打开备份并按默认间隔运作后,京东云 OSS bucket 中在 `{node_id}/{app_id}/preview/` 与 `.../published/` 两个前缀下均按期出现 `*.tar.zst`,解开后顶层恰为 `claude/` 与 `workspace/`。
2. 人为删掉 `workspace/` 下一个子目录后,从最近快照恢复:workspace 内容复原,期间的会话 transcript 可被 Claude resume(最坏接受丢失末一条记录)。
3. 快照超过保留份数或 7 天上限后被自动清理,bucket 前缀内数量与时间窗收敛于配置值。
4. Preview 恢复不影响 Published 目录,反之亦然;跨 role / 跨 App 的 `snapshot_key` 一律被拒绝。
5. 控制面或无 `JDCLOUD_OSS_*` 时:Console 快照列表返回 `enabled=false`;agent_node 打开开关但缺凭证时仅告警不快照,其他职责不受影响。
6. 恢复中的并发防护:同 App 同 role 在恢复进行中再次触发恢复 → 409;App 容器非 stopped 状态触发恢复 → 409。
