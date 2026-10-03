> 状态: 已确认 | 日期: 2026-09-20 | 阶段: 待实施

# Agent Session Management — 测试验收

## 关联文档

- PRD: [agent-session-management](../02-PRD/agent-session-management.md)
- TRD: [前端](../03-TRD/agent-session-management-frontend.md)、[后端](../03-TRD/agent-session-management-backend.md)、[数据](../03-TRD/agent-session-management-data.md)
- 任务拆解: [agent-session-management](../07-任务拆解与排期/agent-session-management.md)
- 发布运维: [agent-session-management](../09-发布运维/agent-session-management.md)

## 1. 阻断门禁

以下任一失败即阻断发布：

- Group 或 active Session 菜单多项、少项、顺序错误，或出现 reorder/drag 入口。
- 顶部 New session 未进入 Ungrouped。
- unread 状态不持久、Mark unread 非即时反馈，或 open/Resume 失败仍标 read。
- 14 天无活动未自动归档，或手动/自动归档未清组、restore 未进入 Ungrouped。
- 物理删除在 active 入口可见，或 Archived 入口不能删除。
- 自动归档未使用分批 CAS，覆盖了并发活动/管理操作。
- `last_activity_at` 来源不是 SDK metadata/成功 run，或业务 status 从 SDK 推断。
- Group/Archived counts 不权威，平台 ID 与 SDK ID 不同，或消息从 Transcript 外读取。
- 跨 tenant/App/role 可见或可操作。

## 2. 数据、活动时间与 Catalog

- [ ] `AC-DATA-01` Catalog/API/SDK 使用同一 Session ID；Transcript 是唯一消息源。
- [ ] `AC-DATA-02` Session 有 `unread`、revision、业务 status 与 `last_activity_at`；正常列表不返回 deleting。
- [ ] `AC-DATA-03` Group 无排序字段；Ungrouped 用 null，Archived 用状态视图，无伪组。
- [ ] `AC-DATA-04` owner + status + group + activity keyset 与自动归档扫描索引命中。
- [ ] `AC-ACT-01` SDK metadata 提供的新活动时间可单调同步，旧时间不能覆盖新值。
- [ ] `AC-ACT-02` 成功 run 更新 `last_activity_at`；失败、拒绝或未提交 run 不更新。
- [ ] `AC-ACT-03` SDK metadata/Transcript/run state 不改变或推断 Catalog active/archived/deleting。
- [ ] `AC-CAT-01` list/search/get 和全部 mutation 都含可信 owner predicate。
- [ ] `AC-CAT-02` 三页以上稳定分页无重复遗漏；cursor 不能跨 scope/filter 使用。
- [ ] `AC-CAT-03` archive 清 `group_id`，restore 固定 Ungrouped；两者 revision CAS 竞态恰一成功。
- [ ] `AC-CAT-04` Group `session_count`、`ungrouped_count`、`archived_count` 与权威查询一致。
- [ ] `AC-CAT-05` 非空组删除失败；并发移组/删组不产生悬空 group_id。

## 3. 菜单与前端行为

- [ ] `AC-FE-01` Group 菜单项目及顺序精确为：`Start new session in this group`、`New group`、`Rename group`、`Delete group`。
- [ ] `AC-FE-02` active Session 菜单项目及顺序精确为：`Resume`、`New group from session`、`Add to group`、`Remove from group`、`Mark as unread`、`Archive`。
- [ ] `AC-FE-03` 两个菜单均无 Rename Session、Delete active、drag、Session reorder、group reorder 或其他额外入口。
- [ ] `AC-FE-04` 顶部 `New session` 创建到 Ungrouped；Group 菜单按组新建创建到目标组。
- [ ] `AC-FE-05` `New group from session` 原子收敛为新组 + 当前 Session 入组；部分失败刷新权威状态。
- [ ] `AC-FE-06` Add/Remove group 仅作用于 active Session；Remove 后进入 Ungrouped。
- [ ] `AC-FE-07` Mark unread 点击后未读点、字体和菜单即时更新；API 失败/CAS 冲突回滚并刷新。
- [ ] `AC-FE-08` 直接 open 与 Resume 成功后标 read；history/resume 失败保持 unread。
- [ ] `AC-FE-09` 自动归档通过 refetch 反映；当前 Session 被归档后禁止 send 并按统一规则回退。
- [ ] `AC-FE-10` Archived 入口显示权威 count，提供 Restore 与 Delete permanently；active 入口无物理删除。
- [ ] `AC-FE-11` restore 后 Session 出现在 Ungrouped，不恢复旧组。
- [ ] `AC-FE-12` Preview/Published query key 含 app/cacheIdentity、role、status、group、q、limit，缓存不串线。
- [ ] `AC-FE-13` 菜单、确认框、未读标记、错误提示支持键盘与可访问名称/live region。

## 4. 自动归档调度专项

- [ ] `AUTO-01` `last_activity_at < now-14d` 的 active Session 被归档；恰好边界值按契约一致处理，未满 14 天不归档。
- [ ] `AUTO-02` 每批按稳定 keyset 和 batch limit 扫描，无长事务；多批可续跑直至完成。
- [ ] `AUTO-03` 每行 CAS 同时校验 id、revision、active status 与扫描时 activity；并发成功 run 后 CAS 失败且 Session 保持 active。
- [ ] `AUTO-04` 与 mark unread、移组、手动 archive、restore 并发时不覆盖较新 revision；下一轮可重新评估。
- [ ] `AUTO-05` 自动归档成功原子设置 archived 并清空 group_id，Group/Archived counts 收敛正确。
- [ ] `AUTO-06` 同一批次重试/重复执行幂等，不重复计数、不反复增 revision。
- [ ] `AUTO-07` 单行错误不导致整个批次丢失；错误可观测，下一轮可恢复。
- [ ] `AUTO-08` 调度开关关闭时不扫描；阈值、周期、batch size 配置生效。
- [ ] `AUTO-09` 指标包含 scanned、archived、CAS conflict、error、duration、oldest eligible lag。

## 5. 归档、删除与 Transcript

- [ ] `ARC-01` 手动 Archive 清组并增加 archived_count、减少原 Group/Ungrouped count。
- [ ] `ARC-02` Restore 固定进入 Ungrouped 并正确调整计数。
- [ ] `DEL-01` 只有 archived + idle + revision 匹配可进入 deleting；running 返回 busy。
- [ ] `DEL-02` deleting 后 send 返回 pending；rename/move/read/unread 等 mutation 被拒绝。
- [ ] `DEL-03` 先删唯一 Transcript，再删 Catalog；Workspace 删除调用恒为 0。
- [ ] `DEL-04` Transcript 删除失败保留 deleting 并可重试；Catalog 删除后重复 DELETE 返回 404。
- [ ] `DEL-05` 删除确认文案明确永久删除 Catalog + Transcript、保留 Workspace；取消不发请求。
- [ ] `DEL-06` 当前 Session archive/delete 后按 next → previous → other group → fetch → 新建 Ungrouped → null 回退。

## 6. E2E 与发布验收

- [ ] `AC-REL-01` Preview 完成精确菜单、顶层/按组新建、未读、手动/自动归档、restore 和 Archived delete 闭环。
- [ ] `AC-REL-02` Published 完成同样闭环，同 App Published 共享且 Preview 隔离。
- [ ] `AC-REL-03` 两 tenant、两 App、两 role 直接 ID 猜测全部失败且不泄露差异。
- [ ] `AC-REL-04` Node 离线时 Catalog/Group/Archived counts 可读；history/delete 明确失败，不假成功。
- [ ] `AC-REL-05` 14 天自动归档生产等价调度演练、CAS 冲突注入和断点续跑通过。
- [ ] `AC-REL-06` 删除后 Catalog/Transcript 消失、Workspace 保留证据齐全。
- [ ] `AC-REL-07` feature flag 关闭、新旧前端混合版本和 API 回滚通过。
- [ ] `AC-REL-08` 静态扫描与 UI E2E 证明无 drag/reorder/group reorder。

## 7. 最终发布判定

`AC-DATA-*`、`AC-ACT-*`、`AC-CAT-*`、`AC-FE-*`、`AUTO-*`、`ARC-*`、`DEL-*`、`AC-REL-*` 全部通过后才允许全量。不得用 UI 隐藏代替 API 约束，不得用 SDK 状态替代 Catalog 业务状态，也不得恢复任何 Transcript 副本或 reorder 范围。
