# Agent Workspace 灾难备份(冷快照至对象存储)

> 状态: 已确认 | 日期: 2026-11-03 | 优先级: P1(建议,已随 ADR 确认)

## 关联文档

- 选型决策 [ADR: Workspace 持久化方向选型](../10-决策记录/agent-workspace-backup-decisions.md)
- PRD: [agent-workspace-backup](../02-PRD/agent-workspace-backup.md)
- TRD: [后端](../03-TRD/agent-workspace-backup-backend.md) / [前端](../03-TRD/agent-workspace-backup-frontend.md)
- 上游约束 ADR: [App 运行时架构决策](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md)(ADR-1 会话本地文件化、ADR-2 节点绑定)
- 邻近能力 [agent-workspace-files](./agent-workspace-files.md)(文件管理,无快照语义)
- 对象存储后端 [jdcloud-oss](../../../api/extensions/storage/jdcloud_oss_storage.py)

## 一句话需求

agent_node 周期性把每个 App 的 `workspace/` 与 `claude/` 打包为 tar 快照,上传京东云 OSS,并在节点磁盘损坏后支持手动恢复;不回头做对象存储 SessionStore,不做跨节点自动迁移。

## 背景

ADR-1 已将 runtime transcript 固定为节点本地文件(`claude/`),并接受"节点磁盘损坏不可恢复"的现状。本需求补上**离线冷备**的空白:不改 runtime 读写路径、不动 ADR-2 的节点绑定,仅以高容忍(默认 1h RPO)换取灾难后手动恢复能力。

关键约束全部由 ADR 给出:对象存储不能做原子 append 写(ADR-1)、App 不自动迁移(ADR-2)、App 节点与控制面物理分离(G-10)。离线 tar 快照在这三条边界之外,就是被允许的恢复手段。

## 范围(MVP)

- agent_node 本机周期任务:对 `${AGENT_NODE_APPS_ROOT}/{app_id}/claude/` + `workspace/` 打 tar 快照。
- 上传至专用 bucket 前缀 `agent-workspace-backup/{node_id}/{app_id}/{timestamp}.tar.zst`。
- 保留策略:每 App 最近 N 份(建议 24 )与 7 天上限,由 agent_node 本地清理。
- 恢复:节点重建后,在界面显式对单 App 触发恢复(下载对应快照 → 展开到原路径)。
- MVP 接受"快照时刻 Claude append 中导致尾行截断"的限制,恢复端按"合法尾行"截齐。

## 不做(与 ADR 对齐,明确排除)

- 不做实时流式 transcript 备份(ADR-1 已证错)。
- 不做跨节点自动迁移 / 自动 failover(ADR-2 已否定)。
- 不做单文件粒度备份;粒度是 App 目录整体。
- 不备份容器 `runtime/`(临时层,重建即再生)。
- 不做 PG 合同 transcript 正文落库(transcript 服务永不中断;session 元数据入 PG 是 `agent-session-history` 范畴,单独立项)。

## 依赖与顺序

- 依赖:jdcloud-oss 对象存储后端(已合入 main,commit `b2739cdb`/`4059970d`)。
- 建议顺序:先于任何"在线迁移/failover"类需求立项;可与 `agent-workspace-files` 一期并行。

## 验收口径(草稿,PRD 阶段细化)

1. agent_node 能对单 App 打 tar 并上传成功,key 前缀按 `{node_id}/{app_id}` 隔离。
2. 截尾的 transcript JSONL 恢复后仍能被 Claude resume(MVP 情况下可丢最后 1 行)。
3. 毁灭性损毁 `workspace/` 子目录后,手动恢复可回到的某历史时间点服务可用。
4. 保留份数与 7 天上限生效:旧快照被清。
5. 凭证 scope 验证:所用 OSS AK 只能写 `agent-workspace-backup/` 前缀,不能读用户访问主存储的数据。
