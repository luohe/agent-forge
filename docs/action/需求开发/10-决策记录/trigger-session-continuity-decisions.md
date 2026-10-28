> 状态: 已确认 | 日期: 2026-10-24

# ADR:触发器会话持续性(trigger-session-continuity-decisions)

记录触发器持续沟通需求推进过程中产生的关键决策。P1/P2/P3 各阶段决策均汇聚到本 ADR。

---

## 决策 1:持续沟通 ≠ session 复用

### 背景

"持续沟通"是用户层面的承诺("我记得我们之前聊过"),"session 复用"是技术实现手段("同一个 session_id 续跑")。两者容易混为一谈,导致第一期就承诺了 runtime 无法兑现的能力。

### 决策

持续沟通按**两层**实现:
- **层 A: 会话分流**(`ConversationKey`)—— 一次触发归哪条对话主线,由触发器配置或插件自己决定;
- **层 B: session 反查与续跑** —— runtime/facade 按 conversation_key 反查上次 session,**best-effort resume**,失败时显式降级并落 Log。

session 复用是层 B 的**实现细节**,不是用户承诺本身;层 A 是更稳定的契约。

### 理由

- Claude Agent SDK runtime 当前 `session_store=None`,transcript 仅在容器 `claude/` 目录,跨进程/跨实例 resume 不可靠(`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:432`)。
- 若直接把"session 复用"作为承诺,P1 必然失信;通过把承诺拆成 A(机制)+ B(尝试+显式降级),P1 可兑现"可观测、不撒谎"。
- 等 runtime durable resume 落地(P2)后,B 层可以无缝升级到"真连续",而层 A 契约不变。

---

## 决策 2:不建 trigger_session_binding 表,会话反查改走 WorkflowTriggerLog

### 背景

要支持"按 conversation_key 反查上次 session",最直觉的做法是建 `trigger_session_binding(trigger_id, conversation_key, session_id, ...)` 表。但 [agent-session-management-decisions](./agent-session-management-decisions.md) 决策 13 明确:"不建立 binding 表、generation 或映射层"。

### 决策

- **不建**任何 `trigger_session_binding` 或同等性质的映射表;
- 会话反查复用既有 `WorkflowTriggerLog` 的 `session_id` 字段(已经是 trigger 触发记录的 resume 锚点);
- `WorkflowTriggerLog` 新增轻量列(`resume_attempted`、`resume_outcome`、`conversation_key`),不构成"双 ID 映射"。

### 理由

- 决策 13 禁止的是"平台 ID ↔ Claude SDK ID 之间的映射/双 ID 生命周期";`WorkflowTriggerLog.session_id` 是**同一物理 ID 的跨记录引用**(外键性质),日志记录"这次触发用了哪个 session",与映射层语义不同;
- 新增 trigger_session_binding 表等于在 trigger 域重复造 session 目录,与既有 Catalog 职责冲突;
- Log 已是 append-only 审计源,简历索 (trigger_id, conversation_key, finished_at desc) 即可满足反查需求,无新增表成本。

### 影响

- 后续若 Catalog 提供"按 scope+key 反查活跃 session"原生能力,facade 内部可无缝切换实现(Log → Catalog),不影响 trigger 调用方;
- 决策 13/14 **不需要推翻**;若未来要建 binding 表,需另起 ADR。

---

## 决策 3:ConversationKey 的来源采用三级 resolver,不强制单一路径

### 背景

"这次触发属于哪条对话主线"的答案可能来自三处:
- 插件自己有 daemon,最懂业务(京 me 知道群 id 在哪);
- webhook 是裸 HTTP,没有 agent 层,只能由用户在 UI 抽字段;
- schedule 没有 payload,只能整体一份主线或每次新建。

### 决策

定义统一抽象 `ConversationKeyResolver`,按**优先级**顺序解析:

1. **`plugin 自治`**(最高优先级):插件在 `TriggerInvokeEventResponse.conversation.key` 里返回平台不认识语义的命名空间 key;平台仅做透传和 provider 前缀 namespacing 防污染;
2. **`UI 配置 extractor`**:webhook trigger 时,配置者在 AppTrigger 上写 `conversation_key_extractor`(jsonpath chain + fallback),平台执行抽取;
3. **`trigger 主线模式`**:用户在 UI 选 `conversation_key_mode="trigger"`,conversation_key 固定为 trigger_id 本身;
4. **`none`**(兜底):conversation_key=None,每次新建。

任一触发器每次触发只产生一个 conversation_key;plugin 给定了就忽略用户配置,UI 在 trigger-card 上明确显示"这个 key 由插件决定"。

### 理由

- 让"业务规则在哪"跟"业务规则谁最懂"对齐:插件最懂 payload 语义,webhook 没有插件层只能 UI 抽,schedule 没有 payload 可抽天然简化;
- 京 me 用户零配置即可用按群分流;webhook 工程师保留完全灵活度;平台只暴露一致概念;
- 避免平台需要"读懂"每种插件的 output_schema,职责清晰、回归面小。

### 影响

- `TriggerInvokeEventResponse` 需扩展 `conversation` 字段(向后兼容,可选);
- `AppTrigger` 需新增 `conversation_key_mode` + `conversation_key_extractor` + `continuity_window` 字段;
- 平台 UI 在 trigger-card 显示"会话策略"分箱:P1 给每个 trigger 显示一档;P2+ 暴露更多。

---

## 决策 4:不依赖知识库 / Memory / Skill 等外挂能力

### 背景

最初方案 P0 设计曾考虑用"eager knowledge / Memory 注入"近似持续沟通(每次新 session 但恢复上下文)。这是一条绕过 session 复用的捷径。

### 决策

持续沟通**必须**在会话原语(session_id 续跑、transcript 持久化)上成立,**不**借助 Memory / Skill / RAG / Eager Knowledge 等外挂通道。

### 理由

- Memory 是"业务知识沉淀",session 是"对话上下文管理"——两者在 AgentForge 是不同位面;
- Memory 形态摘要会丢失因果序("我说了 A 所以你下一句说 B"),而 transcript resume 保留完整对话序列;
- 外挂通道可作为**补充**(例如 trigger payload 中附带上下文 hint),不能作为**主路径**;
- 用户提出的明确设计约束。

---

## 决策 5:resume 反查能力归属 runtime/facade 层,不放 trigger 层

### 背景

V3.0 设计将"按 conversation_key 反查 session_id"逻辑放在 trigger ProcessTask 或 bridge 内,理由是"trigger 是这个能力的第一个消费者"。

### 决策

把会话反查能力放在 **runtime/facade 层**:

```python
# api/services/agent_session_runtime_facade.py(或新模块)
async def find_session_by_conversation_key(
    scope: Literal["trigger"],      # P3 扩展 "chat"
    scope_id: str,                  # trigger_id
    conversation_key: str,
    tenant_id: str,
    app_id: str,
    within: timedelta,
) -> str | None: ...
```

trigger 调用此 facade 接口;trigger 本身不实现反查逻辑。

### 理由

- "按 key 找最近 session"是 session 域通用查询能力,P3 chat 通道将复用;若放 trigger 层,P3 时代码要从 trigger 层"上抬"或 chat 复制一套,形成分层债;
- V3 终审(见 [trigger-session-continuity 评审记录](../../))明确指出"分层错位会回头咬";
- runtime/facade 已经是 Agent 运行时能力的门户,反查放这里语义自然。

### 影响

- P1 新增 facade 方法,P1 实现是"读 WorkflowTriggerLog";P3 chat 通道复用时,facade 内部实现可切换为"读 Catalog",接口不变;
- trigger 任务层只需"调用 facade + 透传 conversation_key",代码薄。

---

## 决策 6:并发同一 trigger 串行化用 PG advisory lock,不用 Redis 分布式锁

### 背景

同一 trigger 并发触发时,如果两个并发任务各自反查"上次 session",会出现:两人都看到"没有上次" → 都新建,结果同一 trigger 出现两条会话,前端"继续上次"看到的是新的一条,前一条看起来"消失了"。

### 决策

在 `SystemTriggeredSessionService.run()` 的入口,用 **PG advisory lock** 把同一 trigger 的并发串行化:

```python
async with pg_advisory_xact_lock(f"trigger:{trigger_id}"):
    last_sid = await facade.find_session_by_conversation_key(...)
    ...
```

不用 Redis 分布式锁。

### 理由

- 反查本身就是 PG 查询, advisory lock 同库同事务,自然一致;
- trigger 并发假定是低 QPS(schedule 频次低、webhook 量受外部源限速),PG advisory lock 完全够用;
- Redis 锁要解决时钟偏移 / 不可重入 / 解锁原子性,复杂度远超 PG advisory lock;
- 不引入新的中间件依赖。

### 影响

- 同一 trigger 的并发从"可能分裂为多条会话"变为"严格串行,后到者看到前驱已写的 Log,反查命中前驱 session";
- PRD 显式声明:同 trigger 并发不承诺连续性,串行化只是为了反查"读不到幻影"。

### 2026-10-28 修订 — 窄锁模型:锁只管锚点分配,run 串行交给 runner actor

**触发(T1 验收)**:整段 run 包在 advisory lock 事务内时,并发 5 个 webhook 实测
"1 成 4 败 500"。根因链:bridge 下发 `ephemeral=True` → runner actor 终态自回收杀
CLI → 100ms 内排队的 resume 命中 closed-but-registered actor → `RuntimeControlError`
未被 HTTP surface 映射 → 500;且裸 `HTTPStatusError` 逃出 bridge → celery task 死、
不重试、无 FAILED 行。同时长锁把整个 run(秒级)做串行,远超"锚点分配"(毫秒级)
的真实需求。

**修订内容(四件套)**:

1. **窄锁 + RUNNING 锚点先行**:advisory lock 只包"反查 / 首次分配 + 写
   `status=running` 锚点行 + commit"(毫秒级),随后立即放锁;run 在锁外执行,
   终态由 `_finalize_trigger_log` UPDATE 同一行。反查条件相应扩为
   `status IN (running, succeeded)`、时间窗与排序取
   `coalesce(finished_at, created_at)`。
2. **actor `start_run` 排队,不再 fail-fast**:runner `SessionActor.start_run`
   从 `SessionBusyError` 租约改为 `_start_gate` 排队循环 —— 同 session 的后续
   start_run 按 FIFO 等前驱 terminal 后推进,back-to-back trigger 不再撞
   `session_busy`。租约关闭竞态由 `SessionRegistry.get_or_create` 透明重建
   (closed + disconnected → 换新 actor)、`close(sid, actor)` 身份守卫
   (防 ephemeral 回收回调摘掉重建的新 actor)、以及 runner HTTP surface
   `RuntimeControlError → 409 runtime_control_rejected` 收尾。
3. **drop `ephemeral=True`**:trigger run 不再申请"终态自回收"。ephemeral
   自回收(杀 CLI)与紧随其后的 resume 结构性冲突;session 回收交回
   registry 的 idle/stuck sweep。
4. **bridge 错误归一(C)**:非 `AgentServiceRunError` 族异常(未映射
   `HTTPStatusError`、`SessionBusy`、`RuntimeControlRejected`、
   `InstanceUnavailable` 等)在 bridge 内统一归一为 `failed` result —
   task 层按 `result.status` 决策 retry,末次 attempt 落 FAILED 行;裸异常
   不再逃出 bridge(celery task 死、不重试、无审计的旧行为废止)。

**连带修订(login-binding TTL 化)**:bridge 不再主动调
`cleanup_run_scoped_keys` —— 并发同 session 的多个 run 共享同一 run-scoped
binding,先收尾的 run 删键会让仍在排队的 run 拿不到注入;Redis 键统一靠
≤15min TTL 自然过期。函数本身保留(调用方归零),退出条件注释在
`trigger_login_binding_crypto_service` 模块 docstring。

**审计口径变化**:`log_failure=False` 的 celery 中间 attempt 原本"不留审计
痕迹";当 `conversation_key` 存在时锚点必须先行(并发分配原子性),该行无论
如何都会留下并随终态更新。无连续性的旧行为(仅终态一次性写入)保持不变。

---

## 决策 7:resume 失败必须显式归因,不允许静默 fallback

### 背景

resume 失败的原因有 6+ 种,如果统一"失败就新建"而不区分,用户和运维都看不出问题。

### 决策

`WorkflowTriggerLog` 新增两列:`resume_attempted: bool`、`resume_outcome: enum`,枚举值细化:

```
success                          # resume 成功
failed_no_hint                   # 首次触发,无上次 session
failed_conversation_not_found    # conversation_key 从未触发过
failed_session_not_found         # runtime 侧查无此 session(actor 已回收/进程重启)
failed_transcript_missing        # transcript 文件丢失(容器重建/mount 变化)
failed_timeout_window            # 距上次触发超过 continuity_window
failed_concurrency               # 并发串行化导致错过窗口(很少见)
failed_runtime_error             # 其它 runtime 错误
skipped_by_user                  # 用户显式选择"新建对话"
```

前端按 outcome 分支显示降级文案。

### 理由

- 用户应知的体验边界:"为什么这次没续上"是 P1 必须被显式回答的问题;
- 运维排错必需:`failed_transcript_missing` vs `failed_timeout_window` 的根因完全不同;
- 不支持理由(P0 的 `failed_no_hint`)与真正失败(`failed_runtime_error`)应区分。

---

## 决策 8:P1 不承诺,只在 PRD 显式列边界

### 背景

`idle_reclaim=30s` + actor 进程内 dict + container 可能被重建,意味着 P1 即使 conversation_key 命中,facade 反查到的 session_id 也可能在 runtime 侧已经失效。

### 决策

PRD **显式**声明 P1 的边界(用户文档必须读到):

- **不承诺**跨实例、跨进程重启的 durable resume(P2 才有);
- **不承诺**同 trigger 并发场景的连续性(为正确性,串行化先于连续性);
- **不承诺**长程对话(没有 SDK 原生窗口管理);
- **不承诺**链接触发性(同一 trigger_id 但 trigger 类型变了,不算同一主线)。

### 理由

- 不藏短板,避免用户预期错位;
- 把"可观测 + 显式降级"作为 P1 唯一承诺,降低责任范围;
- 为 P2 留缝隙,但不绑定 P2 进度。

---

## 决策 9:Plugin conversation 字段是协议扩展,但向后兼容

### 背景

让插件自治 conversation_key 需要新增返回字段,但既有插件不会返回这个字段。

### 决策

`TriggerInvokeEventResponse` 新增 `conversation: TriggerConversation | None` 字段,默认 `None`(旧插件行为不变),返回的结构:

```python
class TriggerConversation(BaseModel):
    key: str                          # 插件决定的对话锚点
    continue_hint: bool = True        # 平台是否优先尝试续跑
    metadata: dict[str, Any] = {}     # UI 展示辅助(标题/分类/成员数等)
```

### 理由

- 旧插件不返回 `conversation`,resolver 拿不到 key,走"每次新建"分支,行为完全与现状一致;
- 新插件返回 `conversation`,resolver 用 key 反查;
- 平台不升级 SDK 也不会破坏现有插件。

### 影响

- 平台侧在 `core/plugin/entities/request.py` 中扩展;
- 平台对 `conversation.key` 做 provider 前缀 namespacing:`f"{subscription.provider_id}::{conversation.key}"`,防跨插件污染;
- `continue_hint=False` 时,平台**仍写 Log**,但跳过 resume 尝试,直接新建。

---

## 决策 10:webhook extractor 用 jsonpath chain + 显式 fallback,不允许任意代码

### 背景

webhook 没 plugin daemon,要么用户自己写规则,要么平台抽。允许任意代码会引发安全/维护问题。

### 决策

webhook 抽取器配置为受限 DSL:

```python
conversation_key_extractor = {
    "sources": [
        {"type": "body",   "path": "ticket.id"},          # jsonpath
        {"type": "header", "name": "x-slack-channel"},
        {"type": "query",  "name": "issue_id"},
    ],
    "fallback": "none",   # "none" | "trigger" | "new_session"
    "template": "{{1}}::{{2}}",  # 可选,组合多个抽取结果
}
```

执行规则:
- 按 `sources` 顺序尝试,第一个非空结果取胜;
- 全部落空 → 按 `fallback` 处理;
- 默认 `fallback="none"`(每次新建,最保守);
- 抽取时校验值类型(string 或 number),object/array 视为落空。

### 理由

- jsonpath 已是 webhook 配置中的常见抽象,用户学习曲线低;
- 不允许任意 lambda,避免安全审计风险;
- 多个 source 顺序 fallback,覆盖单聊/群聊这种京 me 经典场景。

---

## 决策 11:AppTrigger 新增字段全部 nullable,默认行为=现状

### 背景

AppTrigger 表新增字段需考虑兼容性,既有 trigger 不配置任何"会话策略"时应保持现状。

### 决策

`AppTrigger` 新增字段全部 `nullable`,且默认值对应"每次新对话":

```sql
ALTER TABLE app_triggers
  ADD COLUMN conversation_key_mode VARCHAR(32) NULL DEFAULT NULL,        -- NULL 视为 "none"
  ADD COLUMN conversation_key_extractor JSONB NULL,
  ADD COLUMN continuity_window_seconds INT NULL DEFAULT NULL;             -- NULL 视为 1800(30min)
```

### 理由

- 既有 trigger 升级后行为完全不变;
- 新 trigger 用户**显式**选择"同一对话"或"按字段分对话",而不是被默认改成;
- 数据库 migration 简单,零风险。

---

## 决策 12:P1 不改 Schema 之外的 runtime 行为

### 背景

P1 范围应严格限定在"trigger → facade → runtime"链路上的**胶水层**,不动 runtime 内部。

### 决策

P1 范围**不包括**:
- `session_store → PG`(P2);
- transcript bind mount(P2);
- `_actors` 无界 dict GC(P2);
- runtime side 的 `find_session_by_conversation_key` 接口(P1 由 facade 用 Log 实现)。

P1 仅做:
- `TriggerInvokeEventResponse` 加 `conversation`;
- `AppTrigger` 加 `conversation_key_*` 字段;
- `TriggerContext` 加 `conversation_key`;
- facade 新增 `find_session_by_conversation_key`;
- Bridge:`pg_advisory_lock` 串行化 + 调用 facade 反查 + 把反查的 session_id 作为 TriggerContext.session_id 传给 runtime;
- WorkflowTriggerLog:`resume_attempted`/`resume_outcome`/`conversation_key` 列;
- 前端 trigger-card 显示会话策略 + 历史 badge。

### 理由

- runtime 改动是 P2 的事,混入 P1 无法独立验收;
- P1 可用目标:让"继续使用上次"按钮可点击、可观测,即使 resume 经常失败也能清楚归因;
- 让 P2 的 runtime 改造有明确的"下游消费者"(facade 反查接口),改造可以专注没在胶水层。

---

## 决策 13:P1 验收必须可测试,降级路径用伪 session_id 或 transcript 删除

### 背景

P1 验收"显式降级"需要在测试里稳定复现 resume 失败;但稳态环境下 resume 实际成功率很高(同 instance,同 cwd,idle_reclaim 内),CI 难以复现失败。

### 决策

提供**两类**测试方案,集成测试用 deterministic 失败路径:

1. **伪 session_id**:测试 setup 直接写一条 `WorkflowTriggerLog` 包含不存在的 session_id;trigger 拿到 hint 后 resume 必失败,走 `failed_session_not_found`;
2. **删除 transcript 文件**:先生成 session_x → 手工删除其 transcript 文件 → 再 trigger,resume 必失败,走 `failed_transcript_missing`;
3. **单元测试**:mock facade 的 `find_session_by_conversation_key` 返回不同值,断言下游调用;
4. **集成测试**:跑 1/2 的真实 PGMIL 集成,断言 Log 字段和 HTTP 响应;
5. **并发 advisory lock 测试**:并发 5 个同 trigger 触发,断言 Log 顺序串行、无幻影。

### 理由

- 用伪数据/删除文件比 timing-based(如 idle_reclaim 调短)更稳定;
- 三类测试粒度覆盖(单元/集成/E2E);
- 失败用例和成功用例都必须在 08-测试验收 中显式列出。

### 2026-10-28 修订(T2 实测)— 失联降级由 runner 探针静默同 id 重建,bridge fallback 改用 mock 单测覆盖

**触发(T2 验收)**:按 I2.2.2 实测"重启容器 + 删 session transcript + 再触发",
预期走 `failed_transcript_missing` → bridge 新建新 session;实测 run 在**同一
session id 上 succeeded**(5s,retry 0,无 error),fallback 分支未触发。

**根因**:runner `_resolve_create_or_resume`(为浏览器重开 App 防 CLI 报
"Session ID already in use" 的既有机制）用 `get_session_info` 探测本地
transcript —— 查不到即把 resume **静默降格为同 session_id 的全新 create**。
CLI 全新开档（新 jsonl 首条 `parentUuid=null`),全程无错误浮出，bridge 永远
拿不到 fallback 触发条件。同理"伪 session_id"也必然被降格成 create —— 失联
类降级在 open 阶段不可能失败。

**修订后的降级口径**:

1. **失联类降级(删 transcript / 伪 session_id / 容器重建后 transcript 丢
   失)**：验收标准是"run 必 succeeded、同 session_id、新 transcript 首条
   `parentUuid=null`"。语义等同降级（上下文确实丢失）,trigger 主线锚点是
   "桶"不是"承诺",断点后自然接续，比换 session id 更合理;诊断经
   transcript 断点，与"归因账本已删、诊断走 transcript"的前置修订一致。
2. **bridge 新建 session 的 fallback** 保留为 CLI resume **真报错**(如
   transcript 损坏介于探针与 spawn 之间）的兜底；因探针先行，该路径在集成
   环境不可确定性复现，改由 bridge 单测 mock resume 类 AgentServiceRunError
   覆盖（验收文档 U1.3.5)。
3. 原"伪 session_id → failed_session_not_found"、"删 transcript →
   failed_transcript_missing" 两条集成复现法**作废**;I2.2.1 / I2.2.2 期望
   已按实测改写。

---

## 决策 14:京 me 等具体插件改造不在本需求,只提供协议扩展点

### 背景

京 me / Slack / GitHub 等具体插件如何利用新增的 `conversation` 字段,属于插件自身的事,不属于 Dify 平台需求。

### 决策

本需求**只**交付协议扩展(`TriggerInvokeEventResponse.conversation`、`TriggerConversation` 模型、resolver 链路),不交付任何具体插件的 conversation 实现。

后续每个具体插件(京 me、Slack、GitHub 等)在自己仓库内升级,平台无感。

### 理由

- 平台需求范围明确,不"吃掉"插件仓库;
- 京 me 插件改造应该作为独立的 plugin 升级任务,验证本需求的"插件自治"路径能否走通;
- 同理,webhook extractor 配置的 UI 实现属于前端需求,不属于本需求。

---

## 决策 15:本需求不解决 Runtime 的 durable resume 问题

### 背景

真正的 durable resume 需要 `session_store → PG`、transcript bind mount、`_actors` GC 等 runtime 层改造,工程量大、独立成需求。

### 决策

本需求**不解决**以下 runtime 问题:
- `session_store → PG`(在 `agent-session-management-decisions` 决策 14 已知);
- transcript bind mount 持久化;
- `_actors` 无界 dict GC;
- Preview session ownership 落库。

但本需求 facade 的 `find_session_by_conversation_key` 接口设计**为 P2 的 durable resume 预留**,不需要在 P2 时改动接口。

### 理由

- 单一需求范围可控;
- 避免本需求"无限膨胀到 runtime 重做";
- P2 的需求可以专注于 runtime 改造本身,不需要再设计 facade 接口。

---

## 决策 16:daemon 丢弃 conversation 顶层字段,锚点经 reserved 变量 `__conversation__` 代传

### 背景

决策 9(plugin 自治会话锚点)依赖插件响应顶层 `TriggerInvokeEventResponse.conversation` 回传锚点。2026-10-29 jdme-trigger E2E 实测:插件侧完美产出 `{"key":"jdme:group:...","metadata":{...}}`(加调试 print 实证),但平台侧 `invoke_response.conversation` 恒为 None——当前 Go daemon 反序列化响应时丢弃未知顶层字段(`/app/main` strings 仅见 `conversation_id`,无 trigger conversation 概念),而 `variables`(map)通道完整透明。

### 决策

锚点改走**双通道**,以 reserved 变量为主信道:

- 插件(`jdme-trigger/_conversation_patch.py`)同时发顶层 `conversation`(为 daemon 升级预留)与 `variables["__conversation__"]`(兜底);
- 平台 `dispatch_triggered_workflow`(commit `c55d1933`)`variables.pop("__conversation__", None)`,顶层缺省时还原为 `TriggerConversation` 走既有 resolver;
- 还原后丢弃该 reserved key,不进 `event_variables`、不参与提示词渲染(实测零残留)。

### 后果

- 正面:锚点链路在 daemon 不升级的前提下端到端打通(E2E 4/4:同群续跑、跨群分线、单聊 dm 线全绿);reserved key 零泄漏。
- 负面:`__conversation__` 是插件 SDK 与 dify 侧之间的隐式契约,两边需同步维护;插件响应模型靠 `_conversation_patch.py` 子类化,SDK 原生支持后该 patch 与变量代传一并删除。
- 风险:daemon 未来若原生透传 conversation,双通道并存时顶层优先(代码 `plugin_conv is None` 才回退变量通道),语义不冲突。

---

## 决策 17:插件事件正文经 reserved 变量 `__event_text__` 拼接,提示词模板保持纯指令文本

### 背景

原实现要求用户在提示词模板里手写 `{{event.xxx}}` 占位符,事件内容才能进 agent 输入;用户真实使用方式是"模板只写指令(如'你收到一条京ME消息,分析下内容'),插件给的消息内容应该自动拼在后面一起给 agent"。UI 提示文案本来也承诺"指令会与事件负载拼接",但代码并未兑现。

### 决策

与 `__conversation__`(决策 16)同族的第二个 reserved variables key:

- 插件把"该随提示词给 agent 看的事件正文"放进 `variables["__event_text__"]`(内容由插件设定,如 jdme 的 utterance + reply_context);
- 平台 `dispatch_triggered_workflow` 在模板渲染后将其拼接于末尾(`{prompt}\n\n{event_text}`);模板渲染仍支持 `{{event.xxx}}`,两条机制并存;
- pop 出变量表,不进 `event_variables` 元数据;模板与正文都空时才回退 `json.dumps(variables)`。

### 后果

- 正面:用户模板就是"自己的话"(用户实测原话:"我的提示词是我自己的");事件内容是否给 agent、给什么,完全由插件自治(与决策 9 同向);E2E 实测 agent 从泛答变为精确解析事件+利用 reply_context 规划回复。
- 负面:若模板同时写 `{{event.xxx}}` 占位符而插件也设了 `__event_text__`,同一段内容可能出现两次——文档写明二选一;插件不设该 key 则行为与决策前完全一致(兼容)。
- 风险:reserved key 族在膨胀(`__conversation__`/`__event_text__`),未来 plugin SDK 应把这两个概念提升为响应模型的一等字段,届时 reserved key 退役。

---

## 关联文档

- 需求池: [trigger-session-continuity](../01-需求池/trigger-session-continuity.md)
- PRD: [trigger-session-continuity](../02-PRD/trigger-session-continuity.md)
- 历史裁决: [agent-session-management-decisions](./agent-session-management-decisions.md) 决策 13/14
- 历史裁决: [trigger-agent-runtime-bridge-decisions](./trigger-agent-runtime-bridge-decisions.md) 决策 3/4/7
