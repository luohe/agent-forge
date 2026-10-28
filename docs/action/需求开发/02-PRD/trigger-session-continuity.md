> 状态: 已确认 | 日期: 2026-10-24
> 修订: 2026-10-28 — US-4 / FR-7 / §5.4 / §3.2 标注"本期不做"。resume_attempted / resume_outcome 归因账本被删,因 Claude Agent SDK 的 session transcript 已能反推 resume,平台层不重复记账。详见 [commit abb5ff76](../../../) 与下文 §6 不承诺清单。
> 修订: 2026-10-28(T1 验收)— FR-4 / FR-5 / FR-6 改窄锁模型:锁只管锚点分配(RUNNING 先行落库),run 串行交 runner actor 排队;drop ephemeral;错误归一 failed→celery retry;login-binding 键 TTL 化不主动删。详见 [决策 6 修订](../10-决策记录/trigger-session-continuity-decisions.md#决策-6并发同一-trigger-串行化用-pg-advisory-lock不用-redis-分布式锁)。
> 修订: 2026-10-28(T2 验收)— §8.6 降级口径修订:transcript 丢失/伪 session_id 实测由 runner 探针静默降格为同 id create(run succeeded),断点经 transcript `parentUuid=null` 诊断;bridge 新建 session 仅兜底 CLI resume 真报错。详见 [决策 13 修订](../10-决策记录/trigger-session-continuity-decisions.md#决策-13p1-验收必须可测试降级路径用伪-session-id-或-transcript-删除)。

# PRD:触发器会话持续性(trigger-session-continuity)

## 1. 需求背景

让触发器(schedule / webhook / plugin)支持"持续沟通"——同一个触发器或同一外部实体(如 IM 群、工单、订阅源)跨多次触发维持同一条 agent 会话,而不是每次触发都从零开始。

详见 [需求池条目 trigger-session-continuity](../01-需求池/trigger-session-continuity.md)。

## 2. 用户故事

### 2.1 配置者(App 拥有者/开发者)

**US-1 京 me 群机器人(插件自治,P1)**
> 我装了一个京 me 触发插件,绑定我的 agent 作为机器人 responder。我把机器人拉进三个京 me 群。**预期行为**:同一个群里多次 @ 机器人,机器人记得这个群之前的对话;群里 A 用户提到的话题,机器人下次回应时还能延续。**配置成本**:零,装好就用。

**US-2 工单系统 webhook(UI 配置 extractor,P1)**
> 我的工单系统在某个 ticket 状态变化时 POST 到 Dify 的 webhook。  
> 我在 trigger 配置页面选择"按字段分流",再选 `body.ticket_id`。
> **预期行为**:同一个 ticket 的所有回调进入同一会话;不同 ticket 进入不同会话;不知道 ticket 的进入新会话。

**US-3 每日巡检 schedule(per_trigger 主线,P1)**
> 我配置一个 schedule 每天 09:00 触发"昨日舆情巡检",勾选"同一对话"。
> **预期行为**:agent 在今天能引用昨天的发现做对比("今天新增了 3 条,与昨天相比...")。

**US-4 配置者看到连续性结果(本期不做)**
> ~~我在 trigger 历史页能看到每次触发的:是否尝试续跑、续跑结果、降级的明确原因。~~
> ~~**预期行为**:可观测、可诊断,不需要登进容器看日志。~~

> **2026-10-28 修订 — 砍掉**:实现中删除了 `resume_attempted` / `resume_outcome` 两列
> (Claude Agent SDK 的 session transcript 已能反推 resume,平台层不重复记账),US-4
> 所需的 resume badge 数据源不复存在。诊断可走 Claude 的 session transcript(含完整
> messages / tool calls / 错误),运维触发数与对错仍可读 `workflow_trigger_logs`
> (P0 已有的 status / session_id 列)。如未来要做 F2,需要先决策是否补回归因列
> 或改用其他数据源。

### 2.2 终端消费者(P2 才有显著体验差异)

**US-5 京 me 群成员(P1 间接受益)**
> 我在群里 @ 机器人提问。机器人在同一个 session 里维持我们群的上下文,P1 模式下我可能感受不到强连续性(因为 resume 在 30s idle 后就回收),但**配置者能看到**机器人在尝试,失败有明确归因。
> P2 落地后我才真正感到"机器人记得我们群"。

### 2.3 平台(运维/开发)

**US-6 平台开发者**
> 我作为平台开发者,本期只做机制(ConversationKey 抽象、resolver、facade、审计),不做京 me 插件本身的改造,也不动 runtime 的 durable resume。
> **预期收益**:需求范围封闭,P1 可独立验收;P2 runtime 改造有明确的下游消费者。

## 3. 用户配置体验

### 3.1 三种会话策略

trigger-card 在 trigger 配置表单中显示统一的"会话策略"区(三种触发器类型共用):

```
会话策略:
  ⚪ 每次新对话 (默认)
  ⚪ 同一对话      — 这个触发器一辈子只在一条会话里说话
  ⚪ 按字段分对话 — 按你指定的字段把触发的多次回调分到不同会话
```

**仅 webhook** 显示 extractor 区(仅当选择"按字段分对话"):

```
字段提取(按序尝试):
  ① body:     ticket.id
  ② header:   x-slack-channel
  ③ query:    issue_id
抽取失败时:
  ⚪ 新建对话(默认)  ⚪ 跳过本次  ⚪ 用 trigger 主线
```

**仅 plugin(trigger_type=plugin)** 显示注入式提示:

```
会话策略:
  ⓘ 由插件决定
    插件在执行时返回 conversation.key(详见插件文档)
    当插件未提供时,行为与"每次新对话"一致
  高级: 在订阅参数里设置 conversation_mode 微调插件行为
```

### 3.2 trigger-card 历史列表

~~新增字段(每次触发一行):~~

~~| 列名 | 取值 | 含义 |~~
~~|---|---|---|~~
~~| 状态 | succeeded / failed | 触发本身成败 |~~
~~| resume | ✓ 续跑 / ⚠ 降级 / — 未尝试 | resume_outcome 简化显示 |~~
~~| 锚点 | conversation_key 摘要(f"jdme:group:12345" 或 "trigger:xxx") | 提示归到哪个对话线 |~~
~~| 会话 | session_id 短链 | 点击查看 transcript |~~

> **2026-10-28 修订 — 砍掉**:resume 列(✓续跑/⚠降级/—未尝试)依赖
> `resume_outcome` 字段,已随归因账本一并删除。触发历史仍走 P0 已有的
> status / session_id / conversation_key 仅作排查参考,不加新展示列。

## 4. 功能需求(P1)

### FR-1 ConversationKey 抽象与抽象Resolver

新增 `ConversationKeyResolver`,按优先级解析 conversation_key:

1. plugin 返回的 `conversation.key`(加 provider 前缀 namespacing);
2. webhook extractor(UI 配置);
3. `conversation_key_mode="trigger"`(固定为 trigger_id);
4. 兜底 None(每次新建)。

详见 [决策 3](../10-决策记录/trigger-session-continuity-decisions.md#决策-3conversationkey-的来源采用三级-resolver不强制单一路径)。

### FR-2 TriggerInvokeEventResponse 协议扩展

新增 `conversation: TriggerConversation | None` 字段,向后兼容:

```python
class TriggerConversation(BaseModel):
    key: str
    continue_hint: bool = True
    metadata: dict[str, Any] = {}
```

详见 [决策 9](../10-决策记录/trigger-session-continuity-decisions.md#决策-9plugin-conversation-字段是协议扩展但向后兼容)。

### FR-3 AppTrigger 新增会话策略字段

```sql
ALTER TABLE app_triggers
  ADD COLUMN conversation_key_mode VARCHAR(32) NULL DEFAULT NULL,
  ADD COLUMN conversation_key_extractor JSONB NULL,
  ADD COLUMN continuity_window_seconds INT NULL DEFAULT NULL;
```

详见 [决策 11](../10-决策记录/trigger-session-continuity-decisions.md#决策-11apptrigger-新增字段全部-nullable默认行为现状)。

### FR-4 facade 提供 find_session_by_conversation_key

runtime/facade 层新增:

```python
async def find_session_by_conversation_key(
    scope: Literal["trigger"],
    scope_id: str,
    conversation_key: str,
    tenant_id: str,
    app_id: str,
    within: timedelta,
) -> str | None
```

P1 实现读 `WorkflowTriggerLog`,P3 可切换读 Catalog,接口不变。

> **2026-10-28 修订(窄锁)**:反查条件扩为 `status IN (running, succeeded)`,
> 时间窗与排序取 `coalesce(finished_at, created_at)` —— 锁内先锚 RUNNING
> 行、锁外跑 run,并发后继必须在锚点尚未 succeeded 时就能看到该分配。

详见 [决策 5](../10-决策记录/trigger-session-continuity-decisions.md#决策-5resume-反查能力归属-runtimefacade-层不放-trigger-层)。

### FR-5 bridge 窄锁锚点与 resume 调用(2026-10-28 修订)

`SystemTriggeredSessionService.run()` 采用窄锁两阶段模型:

1. **锁内(毫秒级)**:`pg_advisory_xact_lock(f"trigger:{trigger_id}")` 包
   "反查 / 首次分配 + 写 `status=running` 锚点行 + commit",随即放锁;
2. **锁外(秒级)**:login-binding 注入 → `execute_run` → 终态由
   `_finalize_trigger_log` UPDATE 同一行锚点;
3. **run 的串行交给 runner**:`SessionActor.start_run` 从 fail-fast
   (`SessionBusyError`)改为 `_start_gate` 排队,同 session 的后续 run 按
   FIFO 等前驱 terminal 推进;closed-but-registered 竞态由 registry 透明
   重建 + `close` 身份守卫 + HTTP surface `409 runtime_control_rejected` 收尾;
4. **不再下发 `ephemeral=True`**(终态自回收杀 CLI 与紧随其后的 resume
   结构性冲突);session 回收交回 idle/stuck sweep;
5. **错误归一**:非 `AgentServiceRunError` 族异常(未映射 HTTPStatusError /
   SessionBusy / RuntimeControlRejected / InstanceUnavailable 等)统一归一
   failed result,task 层按 result.status 决策 retry,末次 attempt 落 FAILED 行。

详见 [决策 6 修订](../10-决策记录/trigger-session-continuity-decisions.md#决策-6并发同一-trigger-串行化用-pg-advisory-lock不用-redis-分布式锁)。

### FR-6 WorkflowTriggerLog 审计扩展

新增列:

```sql
ALTER TABLE workflow_trigger_logs
  ADD COLUMN conversation_key VARCHAR(255) NULL,
  ADD COLUMN resume_attempted BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN resume_outcome VARCHAR(32) NULL;
```

~~`resume_outcome` 枚举:~~(**2026-10-28 修订 — 全删**:`resume_attempted` /
`resume_outcome` 归因账本连同列定义一并移除,Claude Agent SDK 的 session
transcript 已能反推 resume,平台层不重复记账,见 [commit abb5ff76](../../../))
- ~~`success` / `failed_no_hint` / `failed_conversation_not_found` /
  `failed_session_not_found` / `failed_transcript_missing` /
  `failed_timeout_window` / `failed_concurrency` / `failed_runtime_error` /
  `skipped_by_user`~~

**2026-10-28 修订(窄锁)**:`conversation_key` 行在锁内即以
`status=running` 锚点提交,锁外 finalize 回填终态;诊断 resume 走 Claude
session transcript 与 worker stderr。

### FR-7 前端 trigger-card 配置 + 历史展示

- 触发器配置表单新增"会话策略"区(三种触发器类型共用);
- webhook 类型显示 extractor 配置;
- plugin 类型显示"由插件决定"提示;
- ~~历史列表新增 resume/badge/锚点/会话链接。~~(**2026-10-28 修订 — 砍掉**:依赖 `resume_outcome`,该列已随归因账本删除。保留 P0 已有的 status / session_id / conversation_key 列。)

## 5. 非功能需求

### 5.1 兼容性

- 既有 AppTrigger 升级后**行为完全不变**(`conversation_key_mode=NULL` 即每次新建);
- 既有 plugin 不返回 `conversation`,resolver 走兜底 None,行为完全与现状一致;
- 既有 schedule 触发流程不变。

### 5.2 性能

- 反查通过 Log 索引 `(trigger_id, status, finished_at desc)`,不引入 N+1;
- advisory lock 不引入跨进程同步开销;
- 数据库 migration 仅加列,不建复合索引。

### 5.3 安全

- `conversation.key` **必须**带 provider 前缀 namespacing;
- webhook extractor 仅允许 jsonpath,不允许任意 lambda;
- `conversation.key` 不透传到 prompt,仅作 metadata;
- 跨 trigger、跨 app、跨 tenant 完全隔离。

### 5.4 可观测(2026-10-28 修订 — 收缩)

- 每次触发必写 `WorkflowTriggerLog`,保留 `conversation_key`(resume 反查键)+ `session_id` + `status`;
- ~~含 resume_attempted/resume_outcome;~~(已删除,Claude Agent SDK 的 session transcript 已含同等信息);
- ~~降级文案按 outcome 精细化;~~(同上没有数据源,降级诊断走 worker stderr + Claude transcript);
- 前端可复制单条 Log 链接供运维诊断(保留 P0 行为)。

## 6. P1 不承诺清单(显式)

详见 [决策 8](../10-决策记录/trigger-session-continuity-decisions.md#决策-8p1-不承诺只在-prd-显式列边界)。

- ❌ 跨实例、跨进程重启的 durable resume(P2 才有);
- ❌ 同 trigger 并发场景的连续性(串行化先于连续性);
- ❌ 长程对话(没有 SDK 原生窗口管理);
- ❌ 跨 trigger 类型的 session 复用(同一 trigger_id 但 trigger 类型变了,不算同一主线);
- ❌ chat↔trigger 通道共享(独立需求);
- ❌ HITL / takeover(独立需求);
- ❌ 历史运行 resume badge + 降级文案(2026-10-28 修订):`resume_attempted` / `resume_outcome` 归因列已删除,Claude Agent SDK transcript 已含同等信息,不再单独标注。

## 7. P2 范围(预告,不在本需求)

- runtime `session_store → PG`;
- transcript bind mount 持久化;
- `_actors` 无界 dict GC;
- preview session ownership 落库;
- 上述任何一项落地,P1 的 facade 反查接口不变。

## 8. 验收标准(摘要)

详见 [08-测试验收/trigger-session-continuity](../08-测试验收/trigger-session-continuity.md)。

P1 必须通过:

1. **机制可用**:三种触发器都能解析 conversation_key 并传递给 runtime;
2. **优先序正确**:plugin > extractor > trigger > none;
3. **失败可观测**:失败 run 必有 FAILED 终态行(含异常归一后的 unexpected_error payload),诊断走 worker stderr + Claude transcript;
4. **并发正确**:同 trigger 并发 5 个,反查无幻影(首个锚定 key→session 后,后继锁内即见 RUNNING 锚点),5 个 run 在同一 session 上 FIFO 排队推进、全部终态落行,transcript 轮次有序;
5. **行为不变**:存量 trigger(未配会话策略)升级后零差异;
6. **可降级**(2026-10-28 T2 修订,实测口径):
   - transcript 丢失或 session 失联(删 jsonl / 伪 session_id):run 必 succeeded —— runner 侧 `_resolve_create_or_resume` 探针查不到本地 transcript 即把 resume 静默降格为**同 session_id 的全新 create**,断点由新 transcript 首条 `parentUuid=null` 诊断(T2 已实测,见决策 13 修订);后继触发自然 resume 进新 transcript,断点后重新接续;
   - CLI resume 真报错(如 transcript 损坏抢在探针与 spawn 之间):bridge 归一 failed → 走既有 fallback 在**新 session id** 上重跑;该路径由单测 mock 覆盖,不要求集成确定性复现。

## 9. 关联文档

- 需求池: [trigger-session-continuity](../01-需求池/trigger-session-continuity.md)
- ADR: [trigger-session-continuity-decisions](../10-决策记录/trigger-session-continuity-decisions.md)
- TRD: [trigger-session-continuity](../03-TRD/trigger-session-continuity.md)
- 接口契约: [trigger-session-continuity-api](../05-接口与数据契约/trigger-session-continuity.md)
- 交互流程: [trigger-session-continuity-flows](../06-交互与流程/trigger-session-continuity.md)
- 任务拆解: [trigger-session-continuity](../07-任务拆解与排期/trigger-session-continuity.md)
- 测试验收: [trigger-session-continuity](../08-测试验收/trigger-session-continuity.md)
- 上游 PRD: [trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)
