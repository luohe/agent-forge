> 状态: 已确认 | 日期: 2026-09-20 | 阶段: 待实施

# Agent Session Management — 任务拆解与排期

## 关联文档

- PRD: [agent-session-management](../02-PRD/agent-session-management.md)
- TRD: [后端](../03-TRD/agent-session-management-backend.md)、[数据](../03-TRD/agent-session-management-data.md)、[前端](../03-TRD/agent-session-management-frontend.md)
- 接口契约: [agent-session-management-api](../05-接口与数据契约/agent-session-management-api.md)
- 测试验收: [agent-session-management](../08-测试验收/agent-session-management.md)
- 发布运维: [agent-session-management](../09-发布运维/agent-session-management.md)

## 1. 执行原则

按 `schema → catalog/CAS → 自动归档 → API → frontend → validation` 实施。平台 ID = SDK ID；Transcript 是消息唯一来源。Catalog 的 `status` 独立维护，不从 SDK 推断；`last_activity_at` 仅由 SDK metadata/成功 run 同步。

明确不实施拖拽 reorder、Session reorder、group reorder、排序字段及相关 API/任务。

## 2. 阶段与出口

| 阶段 | 建议工期 | 出口 |
|---|---:|---|
| A Schema | 1–2 人日 | Session、Group、未读、revision、status 与索引通过 |
| B Catalog/CAS | 2–3 人日 | 管理用例、计数、活动同步、归档/删除状态机通过 |
| C 调度与 API | 2–3 人日 | 14 天自动归档批处理、统一契约与 Transcript 唯一来源通过 |
| D Frontend | 3–4 人日 | 精确菜单、未读、归档/恢复、Archived 删除入口完成 |
| E Validation/发布 | 2–3 人日 | P0、隔离、调度、删除与回滚证据齐全 |

## 3. 阶段 A — Schema

### A-01 Session Catalog

- [ ] 建 `agent_sessions`：owner key、SDK 同值 ID、title、`active/archived/deleting`、`run_status`、nullable group、`unread`、revision、`last_activity_at` 与审计字段。
- [ ] 建 owner + status + group + `last_activity_at DESC,id DESC` keyset 索引和自动归档扫描索引。
- [ ] 定义 UTC、14 天阈值、revision 原子 CAS 和合法状态迁移。
- [ ] 不增加 reorder/group reorder position 字段。

### A-02 Session Group

- [ ] 建 owner scope 下的 Group：name、revision、时间字段；不增加排序字段。
- [ ] 提供权威 Group `session_count`、`ungrouped_count`、`archived_count`。
- [ ] `Ungrouped` 与 `Archived` 不建伪组。

## 4. 阶段 B — Catalog、活动同步与 CAS

### B-01 Session/Group 管理

- [ ] 实现 list/search/get、group create/rename/empty-delete、Session move、mark unread/read、archive/restore/delete。
- [ ] 顶部 create 默认 `group_id=null`；按组 create 显式传目标 group。
- [ ] archive 无论手动或自动均清空 `group_id`；restore 固定 `group_id=null`。
- [ ] archived Session 不可移组；物理删除只允许 archived Session。
- [ ] 除 create 外 mutation 使用 revision CAS；非空组删除由服务端拒绝。

### B-02 活动时间与状态边界

- [ ] 从 SDK metadata/成功 run 同步 `last_activity_at`，同步写入必须保持单调不倒退。
- [ ] 成功 run 的提交路径更新 `last_activity_at` 与 revision；失败/未接受的 run 不刷新活动时间。
- [ ] SDK metadata 只用于活动时间同步，不映射或推断 Catalog `status`。
- [ ] open/Resume 成功标已读；失败不改；Mark unread 立即提交 CAS。

### B-03 物理删除

- [ ] archived + idle + revision 匹配后 CAS 为 deleting；running 返回 `session_busy`。
- [ ] deleting 后新 send 拒绝；先删唯一 Transcript，再删 Catalog；Workspace 不删除。
- [ ] Transcript 删除失败保留 deleting 并可重试；Catalog 已删除后重复 DELETE 返回 404。

## 5. 阶段 C — 自动归档调度与 API

### C-01 自动归档调度任务

- [ ] 增加周期调度任务，扫描 `status=active AND last_activity_at < now-14d`。
- [ ] 使用稳定 keyset 分批读取；每批有上限、超时与可续跑 cursor，避免长事务和全表锁。
- [ ] 每行使用 `id + revision + status=active + last_activity_at=cutoff前值` CAS 更新为 archived，并清空 `group_id`。
- [ ] CAS 失败视为并发活动/管理操作，不重试覆盖；下一轮重新评估。
- [ ] 批次可安全重跑，记录 scanned/archived/conflict/error/duration/lag 指标。
- [ ] 覆盖调度关闭、单批大小、运行周期和 14 天阈值配置；默认阈值固定 14 天。

### C-02 API 契约

- [ ] Session summary 增加 `unread`；列表返回 Group 与 Archived 权威 counts。
- [ ] 暴露 group create/rename/delete、Session move/read/unread/archive/restore 和 Archived delete。
- [ ] create 支持可选目标 group；顶部调用不传 group，按组入口传 group。
- [ ] OpenAPI 与生成 TS client 固定契约；SSE 仍是唯一手写 transport 例外。

### C-03 ID 与 Transcript

- [ ] create/send/events/stop/HITL/history/resume 使用同一 ID，并先做 owner 授权。
- [ ] history/resume 只读 Claude SDK Transcript；禁止 Conversation/Message、SessionStore、PG fallback 或其他副本。
- [ ] status 不从 SDK/Transcript 推断；Catalog unavailable 时不得以 SDK 状态代替。

## 6. 阶段 D — Frontend

- [ ] `D-01` 顶部 `New session` 始终创建至 `Ungrouped`。
- [ ] `D-02` Group 菜单严格为 `Start new session in this group / New group / Rename group / Delete group`。
- [ ] `D-03` active Session 菜单严格为 `Resume / New group from session / Add to group / Remove from group / Mark as unread / Archive`。
- [ ] `D-04` 实现 unread UI；Mark unread 立即更新，open/Resume 成功标 read，失败不标 read。
- [ ] `D-05` 手动/自动 archive 清组；restore 固定进入 Ungrouped。
- [ ] `D-06` Archived 独立分页和权威 count；物理删除只在 Archived 入口提供。
- [ ] `D-07` 实现 Group/Archived count 的 optimistic 调整、CAS 回滚与最终 refetch。
- [ ] `D-08` 当前 Session 归档/删除回退：next → previous → other group → fetch → 创建 Ungrouped → null。
- [ ] `D-09` 补齐错误矩阵、i18n、键盘、焦点和 live region。

## 7. 阶段 E — Validation 与发布

- [ ] Preview/Published E2E 覆盖精确菜单、两种新建入口、未读、手动/自动归档、恢复与 Archived 删除。
- [ ] 自动归档边界（恰好 14 天）、批次续跑、CAS 冲突、重复执行与失败恢复通过。
- [ ] 验证 SDK metadata/成功 run 同步 last activity，且 status 不从 SDK 推断。
- [ ] 两 tenant、两 App、两 role 隔离 100% 通过。
- [ ] 验证 Group/Archived counts、Transcript 删除和 Workspace 保留。
- [ ] 文档与代码扫描确认不存在 reorder/group reorder 能力。

## 8. MVP 完成定义

1. 两类菜单项目与顺序严格符合产品要求，无额外项；
2. 顶部新建到 Ungrouped，按组新建到目标组；
3. unread 即时 UI、成功 open/Resume 标 read 完整；
4. 14 天自动归档与手动归档均清组，restore 到 Ungrouped；
5. 自动归档采用批处理 CAS，并有测试、指标和可回滚开关；
6. Group/Archived counts 权威且最终一致；
7. 物理删除仅在 Archived 入口，删除 Transcript/Catalog 而保留 Workspace；
8. last activity 仅按 SDK metadata/成功 run 同步，业务 status 不从 SDK 推断；
9. 平台 ID = SDK ID，Transcript 是消息唯一来源；
10. 无拖拽 reorder、Session reorder 或 group reorder。

每阶段验收后独立提交，不 push，除非用户另行要求。
