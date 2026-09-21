> 状态: 已确认 | 日期: 2026-09-20 | 阶段: 待实施

# Agent Session Management — 发布运维

## 关联文档

- PRD: [agent-session-management](../02-PRD/agent-session-management.md)
- TRD: [前端](../03-TRD/agent-session-management-frontend.md)、[后端](../03-TRD/agent-session-management-backend.md)、[数据](../03-TRD/agent-session-management-data.md)
- 任务拆解: [agent-session-management](../07-任务拆解与排期/agent-session-management.md)
- 测试验收: [agent-session-management](../08-测试验收/agent-session-management.md)

## 1. 发布目标与不可变边界

发布 Session Catalog、精确菜单、未读、Group/Archived counts、14 天自动归档、手动归档/恢复，以及仅在 Archived 入口开放的物理删除。

- 平台 ID = SDK Session ID；Transcript 是消息唯一来源。
- 顶部 New session → Ungrouped；按组新建只通过 Group 菜单入口。
- Group 菜单严格四项；active Session 菜单严格六项，不允许额外动作。
- Archive 清组，Restore → Ungrouped。
- `last_activity_at` 只由 SDK metadata/成功 run 同步；Catalog status 不从 SDK 推断。
- 自动归档按稳定分页分批逐行 CAS；不得覆盖并发活动。
- 物理删除仅在 Archived 入口，删除 Catalog + Transcript，保留 Workspace。
- 不发布拖拽 reorder、Session reorder、group reorder、排序字段或相关 API。

## 2. 发布单元与开关

| 开关 | 作用 | 默认 |
|---|---|---|
| catalog read | Session/Group/Archived 列表、搜索、计数 | 关 |
| unread mutations | mark unread/read | 关 |
| session/group mutations | 新建组、改组、归档、恢复、组管理 | 关 |
| auto archive scheduler | 14 天无活动批量归档 | 关 |
| session physical delete | Archived deleting CAS 与 Transcript/Catalog 删除 | 关 |
| session management UI | 新侧栏、菜单、未读和 Archived 入口 | 关 |

开关支持 tenant/App allowlist 与 Preview/Published 独立灰度。自动归档和物理删除必须独立止血；关闭 UI 不等于关闭 API/调度。

## 3. 发布前门禁

- [ ] OpenAPI/生成 client 包含 `unread`、revision、Group/Archived 权威 counts 和所需 mutation。
- [ ] 顶部 New session、Group 四项菜单、active Session 六项菜单逐项截图/E2E 验收，无 reorder 项。
- [ ] Mark unread 即时 UI；open/Resume 成功标 read，失败不改。
- [ ] 手动/自动 Archive 清组，Restore 固定 Ungrouped。
- [ ] 自动归档扫描索引、稳定 keyset、batch limit、逐行 CAS、重试和调度开关演练通过。
- [ ] SDK metadata/成功 run 活动同步及单调性通过；status 独立性测试通过。
- [ ] Group/Archived count 与明细对账通过。
- [ ] Archived 删除确认、running 拒绝、deleting send 拒绝、Transcript 先删和 Workspace 保留通过。
- [ ] 两 tenant、两 App、两 role 隔离通过。

## 4. 分阶段发布

### 4.1 Schema 与只读

1. 部署 Session/Group、`unread`、activity/archival 索引与 deleting 状态，保持旧 UI。
2. 内部 allowlist 开启 catalog read，核对 Group/Archived counts、排序和分页。
3. 观察 DB 延迟、索引命中和 owner 拒绝。

### 4.2 活动同步、未读与管理

1. 开启 SDK metadata/成功 run → `last_activity_at` 同步，先只观测不启调度。
2. 开启 unread 与 group/session mutation；验证 CAS 冲突、菜单、顶层/按组新建。
3. Preview 稳定后扩到 Published 测试 App。

### 4.3 自动归档

1. 影子扫描仅记录 eligible 数量、oldest lag 和预计批次数，不写数据。
2. 内部 tenant 开启小 batch 写入，核对 archived 数、清组和 CAS conflict。
3. 逐步提高 batch/allowlist；观察 DB 锁等待、任务时长、冲突率和调度积压。
4. Preview/Published 均通过 14 天边界与并发成功 run 注入后再全量。

### 4.4 物理删除

1. 仅内部 Archived 入口开启；确认 active 无删除入口。
2. 演练 idle 删除、running 拒绝、Transcript 失败重试和 Workspace 保留。
3. 按 Preview → Published 测试 App → 分批全量扩展；保留独立开关至少一个回滚周期。

每一步记录开关、版本、指标、测试 ID、负责人和继续/停止结论。

## 5. 指标与告警

### 5.1 核心指标

- Catalog list/search、group mutation、read/unread、archive/restore/delete 的量、延迟、错误率和 CAS conflict。
- SDK metadata sync、成功 run sync 的成功/失败/延迟；`last_activity_at` 倒退拒绝数。
- auto archive run 数、scanned、eligible、archived、CAS conflict、error、duration、batch 数、oldest eligible lag。
- 手动/自动 archive 后仍有 group_id 的记录数，必须为 0。
- restore 后非 Ungrouped 数，必须为 0。
- Group count/Archived count 与明细对账偏差。
- unread mutation 回滚率；open/Resume 成功后仍 unread 的异常数。
- deleting 数量/年龄、Transcript 删除重试和最终完成率；Workspace 删除调用数必须为 0。
- 不合法 reorder/group reorder API 调用或 UI 埋点必须为 0。

### 5.2 告警建议

- 自动归档连续两个调度周期未成功、oldest eligible lag 持续增长或 error rate 超冻结阈值。
- CAS conflict 突增并伴随成功 run，先检查扫描快照和活动同步，不降低 CAS。
- Group/Archived count 偏差持续两个采样周期。
- active Session 被物理删除、deleting 后 send 成功、Workspace 删除调用非零：立即停止。
- status 与 SDK 状态出现自动映射代码路径或指标：阻断发布并回滚。

## 6. Runbook

| 现象 | 判断 | 处置 |
|---|---|---|
| 自动归档积压 | 调度失败、batch 太小或索引未命中 | 关闭写入保留影子扫描，修复后从 keyset 续跑；不做无 CAS 全量更新 |
| CAS conflict 高 | Session 刚有成功 run/管理操作 | 视为保护生效，核查 activity 同步；不得覆盖重试 |
| 14 天内 Session 被归档 | cutoff/时区/活动同步错误 | 立即关闭 scheduler，保留 Catalog，按 revision 审计后有条件 restore 到 Ungrouped |
| Archive 后仍在组内 | 更新非原子或缓存陈旧 | 暂停归档扩量，核对 DB 权威值；修复后 refetch counts |
| count 不一致 | 聚合/缓存未收敛 | 以权威查询校正，暂停相关 mutation 扩量 |
| open 成功仍 unread | mark-read CAS/调用缺失 | 保持内容可用，补发基于最新 revision 的 mark-read |
| open 失败却已 read | 调用时序错误 | 停止 unread 扩量，恢复为失败前权威状态 |
| deleting age 超阈值 | Runtime/Transcript 删除失败 | 保留 deleting，修复后幂等重试，不恢复 active |
| SDK 与 Catalog status 不一致 | 非问题，二者语义独立 | 不做自动映射；仅依据 Catalog 提供业务行为 |

## 7. 回滚

1. 先关闭 physical delete，再关闭 auto archive scheduler，随后按影响关闭 mutation/UI；catalog read 可保留。
2. 回滚不 drop Session/Group 表，不删除 Transcript/Workspace，不反向构造消息副本。
3. 已自动归档的数据不批量盲目恢复。仅基于调度 run ID、审计 cutoff、当前 revision/status 做受控恢复；恢复目标固定 Ungrouped。
4. 若错误归档后 Session 已被用户 restore、修改或重新运行，CAS 不匹配即跳过人工复核。
5. 已进入 deleting 的 Session 不恢复 active；由兼容清理任务继续处理。
6. UI 回滚仍须隐藏 active 物理删除并理解 archived/deleting；否则先关闭相关 API/send。

## 8. 量化发布门禁

- 菜单项目集合/顺序、顶层新建、未读、归档/恢复 E2E 通过率 100%。
- 跨边界成功访问、14 天内误归档、Archive 后残留 group_id、Restore 后非 Ungrouped、Workspace 删除均为 0。
- 自动归档任务可续跑，逐行 CAS 覆盖率 100%，无无条件批量更新。
- Group/Archived counts 最终一致，冻结窗口内对账偏差为 0。
- last activity 来源审计仅含 SDK metadata/成功 run，status 推断路径为 0。
- active 删除入口和 reorder/group reorder 能力为 0。

证据齐全并完成发布门禁签字后，本文才能改为“已完成”。
