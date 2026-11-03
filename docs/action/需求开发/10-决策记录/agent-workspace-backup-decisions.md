> 状态: 已确认 | 日期: 2026-11-03 | 调研负责人: Claude Code

# Agent Workspace 持久化方向选型 — 决策记录

## 关联文档

- 需求入口: [agent-workspace-backup](../01-需求池/agent-workspace-backup.md)
- 上游约束 ADR: [ADR-1 会话持久化从对象存储 SessionStore 转为节点本地文件](./claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-1会话持久化从对象存储-sessionstore-转为节点本地文件)、[ADR-2 App 绑定节点](./claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-2app-绑定节点每-app-一个容器替代全局共享-worker--跨-worker-恢复)
- 对象存储后端: 本仓库 [jdcloud-oss storage](../../../api/extensions/storage/jdcloud_oss_storage.py)(commit `b2739cdb` / `4059970d`)
- 节点承载与隔离: [agent-node-placement PRD](../02-PRD/agent-node-placement.md)、[App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- PRD: [agent-workspace-backup](../02-PRD/agent-workspace-backup.md)
- TRD: [后端](../03-TRD/agent-workspace-backup-backend.md) / [前端](../03-TRD/agent-workspace-backup-frontend.md)

## 背景

现状事实(代码与既有 ADR 核实):

1. **会话与工作区落本地是唯一真相**。[ADR-1](./claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-1会话持久化从对象存储-sessionstore-转为节点本地文件) 明确：放弃平台自建 SessionStore/chunk，Claude Code 写本地 `CLAUDE_CONFIG_DIR=/app-data/claude`，resume 依赖本地 `claude/`；第一期接受"节点磁盘损坏不可恢复"。
2. **App 绑定节点,不自动迁移**。[ADR-2](./claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-2app-绑定节点每-app-一个容器替代全局共享-worker--跨-worker-恢复):节点不可用时该 App 不可用(409)等待原节点恢复;跨节点恢复无现有基础。
3. **持久挂载范围受限**:只挂 `workspace/` 与 `claude/`(`-v`);容器内固定 UID、drop caps、no-new-privileges(G-9);App 节点与控制面物理分离(G-10);`AGENT_NODE_APPS_ROOT` 所在 FS `disk_free_pct ≥ 10%` 是接入条件([agent-node-placement FR-3](../02-PRD/agent-node-placement.md))。
4. **ADR-1 不推翻的理由**:对象存储无原子 append、跨 Worker 并发安全性缺口、chunk/manifest/CAS 缺口。这些难点只针对"把 runtime transcript 直接写 OSS" 的场景;**离线冷备份**不具有同等约束(快照是"一次打包、多副本存储、读路径与 runtime 无关")。
5. **下一项相邻需求**:`agent-workspace-files`(已完成一期)建立 Console→Node Agent→宿主机 workspace 的文件管理链路,不引入快照语义。
6. **触发问题**:节点单盘损坏 = App workspace + 全部 session 正文永久丢失;目录占用 `AGENT_NODE_APPS_ROOT` 无外部副本。

问题框定:在不违反 ADR-1(不回头做对象存储 SessionStore)与 ADR-2(不做跨节点自动迁移)的前提下,如何给 App 的 `workspace/` 与 `claude/` 提供灾难恢复能力。

## 候选方案对比

| 维度 | A. 节点本地主存 + 定期快照 → 京东云 OSS(推荐) | B. 核心元数据入 PG + workspace 快照 | C. 共享 POSIX 网络盘(如 NFS) |
|---|---|---|---|
| 与 ADR-1 是否冲突 | 不冲突(离线冷备份,不改 runtime 写路径) | 不冲突,但 PG 承担不了文件真相,仍需快照 | 不冲突,但 N/A 主存 |
| 与 ADR-2 是否冲突 | 不冲突(恢复=节点上线后手动/半自动恢复) | 不冲突 | **冲突**:跨节点共享存储重新引入全局共享存储 + fencing 的复杂度 |
| 与 G-9/G-10 门禁是否冲突 | 不冲突(快照仍走内网出 OSS,不引入共享挂载) | 不冲突 | **冲突**:跨 App 节点共享存储破坏物理隔离模型 |
| 解决"节点磁盘损坏" | 解决(RPO = 快照间隔) | 部分解决(仅元数据) | 解决(底层多副本) |
| 解决"App 跨节点迁移" | 不解决 | 不解决 | 解决 |
| 实施成本 | 低-中(agent_node 定时任务 + OSS 客户端,两者已具备) | 中(双重架构,PG 单独演进仍需快照兜底) | 高(额外引入 NFS/共享文件服务,变更安全门禁) |
| 操作复杂度 | 低(快照保留/清理策略简单) | 中 | 高(依赖容器有持有权、锁语义、git/NFS 已知坑) |
| 恢复使用成本 | 手动恢复 tar → 原节点(或新建节点同名 app_id) | 手动恢复 tar + PG 视图 | 透明 |
| 风险 | 快照时刻 Claude 正在 append transcript → 尾部半行(JSONL 截断);oss key 需要 `{node_id}/{app_id}` 隔离 | 同 A + PG 一致性无额外收益 | git/文件锁在 NFS 上的已知问题、POSIX 语义差异 |

### 关键判断

- **ADR-1 否定的不是"对象存储@",而是"把 runtime transcript 当在线主存写对象存储"**。离线冷快照规避了那个 ADR 被打败的全部约束(append 原子性、并发安全、CAS/manifest),完全在 ADR-1 决策边界之外。
- **B 不是独立方案,是 A 的正交补充**。PG 捞"会话索引"解决的是展示/检索层问题(`agent-session-history` 需求范畴),解决不了 workspace 文件丢失。把 B 当主方案会把事情做歪。B 中真正有价值的部分(session 元数据索引)应独立排期到 `agent-session-history`,与本需求不绑。
- **C 与 ADR-2 + 安全门禁同时冲突**,且在 Claude Code/git 的 POSIX 锁语义上有已知坑(NFS/lockd),超出本改动合理范围。

## 决策

**采用方案 A:节点本地仍是唯一在线真相,`workspace/` 与 `claude/` 由 agent_node 周期打包为 tar(压缩),上传京东云 OSS bucket,挂载点仍是宿主目录。**

主要参数(供 PRD/TRD 定稿):

- **快照内容**: `${AGENT_NODE_APPS_ROOT}/{app_id}/claude/` 与 `workspace/` 全部;`uploads/` 也算入 workspace 内。
- **关键 key 空间**: `agent-workspace-backup/{node_id}/{app_id}/{yyyyMMdd-HHmmss}.tar.zst`。`node_id` 作前缀隔离多节点同名 app_id(虽然现阶段 app_id 全局唯一,仍预留异地扩容后恢复语义)。
- **触发者**: `agent_node` 本机循环(不经过控制面 Celery)。理由:离宿主机目录最近,不需要为控制面新增 Node→Console 的打包 API(保持控制面→Node Agent 单向信任与网络限定,G-12)。
- **策略下发**: agent_node 启动读取环境变量 `AGENT_NODE_WORKSPACE_BACKUP_*`(沿用既有 env 注入模式);快照 interval 默认 1 小时。
- **保留策略**: 每 App 保留最近 N 份(建议 N=24) + 超过 7 天一律清。由 agent_node 本地清理,控制面不参与。
- **MVP 一致性口径**: 接受 Claude Code 正在 append JSONL 时可能拷到尾半行。恢复时读 JSONL 的"合法尾行"截到最后的完整行,被裁尾的行丢弃。此为"快照一致性"的 MVP 限制,以恢复鲁棒换实现复杂度。后续可升级为"静默(quiesce) Runner 再打包"——此次不做。
- **不自动恢复**: 节点磁盘重构后由用户在界面显式"从快照恢复"(可选 import 路径),不在平台里做自动 fail-over(继续遵守 ADR-2)。

### 方案点名的不做

- 不做:实时流式备份(transcript append follower,S3 multipart chunk)。ADR-1 已证错。
- 不做:自动跨节点迁移/自动 failover。ADR-2 已否定。
- 不做:快照覆盖单文件级别。粒度是 App 目录整体,恢复按 App 整体。
- 不做:备份 `runtime/`(`-v` 没有用,容器重建即重新生成)。

## 后果

### 正面

- 节点磁盘损坏不再不可逆,RPO 可控(默认 1 h 快照间隔)。
- 与 既有安全门禁(G-9/G-10/G-12)、ADR-1/ADR-2 完全兼容;没有违反"不回头与"的禁止。
- 实施在 agent_node 单侧,不动 Console 代码路径,不动 Runner 容器规约。
- `jdcloud-oss` 后端已落地,直接使用同一存储抽象即可,无新增依赖。

### 负面

- MVP 存在"快照时压截断 JSONL 尾行"一致性限制;恢复需在运行时做尾行合法行截断。
- agent_node 需要携带京东云 OSS AK/SK(或走 vm 开放鉴权),凭证 scope 需要控制仅可写 backup bucket 的前缀。
- 占用 OSS 计费成本(该与快照间隔、保留份数、App 规模线性相关,RPO 亮人工可控)。

### 风险与缓解

| 风险 | 缓解 |
|---|---|
| 快照时刻 transcript 处于写中,尾半行 | 恢复时"截到合法尾行";在 PRD 中明确接受 |
| Node Agent 不会并发快照同一 App | 每 App 单次快照 in-flight 锁(agent_node 内本地锁) |
| 同一节点上快照与容器大量写并发导致 IO 压力 | 快照 ini 允许按 `nice -n` 优先级降低;后续可加 `IONICE` |
| bucket 权限过宽 | 专用 OSS 账户 + bucket policy 按 prefix 限定写 `agent-workspace-backup/*` |
| 快照文件中含 secret/transcript | bucket 开启服务端加密;快照数据不经控制面,符合 G-10 隔离 |

## 验证方式

调研阶段已核实:ADR-1/ADR-2 原文、LocalFileStore/entrypoints 代码、jdcloud-oss 已合入。PRD/TRD 建立后,验证口径至少包括:

1. 单元/集成: agent_node 能对单 App 打 tar 并成功上传到 jdcloud bucket 的 key(路径前缀正确)。
2. 一致性: 恢复时截尾的 transcript JSONL 可被 Claude resume(或明确丢尾行不阻塞 resume 的有效性经时证)。
3. 演练: 损毁 `workspace/` 一个子目录,手动恢复后 workspace 视图与服务正常。
4. 策略: 超出保留 N 份与 7 天上限的旧快照被清理。
