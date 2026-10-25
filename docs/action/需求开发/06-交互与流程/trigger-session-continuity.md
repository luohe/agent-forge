> 状态: 已确认 | 日期: 2026-10-24

# 交互与流程:trigger-session-continuity

触发器会话持续性的关键时序、状态、异常流程。

## 1. 用户配置旅程

### 1.1 京 me 群机器人(插件自治)

```
[配置者]  → Console → App → 添加 trigger → 选 Plugin
   │
   ├─ 选定 Plugin(京 me)
   ├─ 选定 Event(chat_message)
   ├─ 填写 Subscription parameters(按插件文档)
   │     └─ 可能包含 conversation_mode(auto/per_user/per_group)
   │
   └─ 保存 → trigger-card 显示"会话策略: 由插件决定"

[终端用户] 在京 me 群里 @ 机器人
   │
   ▼
机器人(插件 daemon)处理事件
   ├─ 提取 group_id / sender_pin / chat_type
   ├─ 决定 conversation.key = f"jdme:{robot}:group:{group_id}"
   └─ 返回 TriggerInvokeEventResponse(conversation=..., variables=...)
   ▼
Dify 平台 task 层
   ├─ resolver: plugin 给定了 key → 用 f"{provider}::{key}"
   ├─ TriggerContext(conversation_key=...)
   ▼
bridge(run)
   ├─ advisory lock
   ├─ facade.find_session_by_conversation_key(...)
   │    ├─ 上次本群有 succeeded Log → 返回 last_session_id
   │    └─ 否则 → None
   ├─ session_id = last_session_id or create_session()
   ├─ execute_run(session_id,...)
   │    ├─ resume ✓ → runtime 继续上次对话
   │    └─ resume ✗ → 归因 + 降级新建
   ├─ Log 写入(conversation_key, resume_outcome)
   ▼
trigger-card 历史徽章: ✓续跑 / ⚠降级
```

### 1.2 工单 webhook(UI 配置 extractor)

```
[配置者] Console → App → 添加 trigger → 选 Webhook
   │
   ├─ 创建后拿到 URL
   ├─ 会话策略选"按字段分对话"
   ├─ extractor:
   │   sources[0]: body.path = "ticket.id"
   │   fallback: "none"
   │
   └─ 保存

[工单系统] 工单 #12345 状态变化
   │
   ▼
POST https://dify/webhook/<id>? ...
   body: {"ticket": {"id": 12345, "state": "reopened"}, ...}
   ▼
Dify task
   ├─ resolver:
   │   ├─ plugin? No
   │   ├─ extractor? Yes
   │   │   ├─ sources[0] body.ticket.id → "12345"
   │   │   └─ 取 "12345"
   │   └─ 返回 "12345"
   ├─ 加 trigger 前缀 → conversation_key = f"webhook:{trigger_id}:12345"
   ├─ TriggerContext(conversation_key,...)
   ▼
bridge 同上
```

### 1.3 每日巡检 schedule(per_trigger 主线)

```
[配置者] 添加 schedule trigger
   ├─ cron: 0 9 * * *
   ├─ 会话策略: "同一对话"
   └─ 保存

[每天 09:00] Celery beat → run_schedule_trigger
   ├─ resolver: mode="trigger" → key = f"trigger:{trigger_id}"
   ├─ TriggerContext(conversation_key=f"trigger:{trigger_id}", ...)
   ▼
bridge 同上:跨天反查 + idle_reclaim 后 resume 失败很常见 → 显式降级
```

## 2. 触发时序(核心)

```
┌─────────────────────────────────────────────────────────────────┐
│  Celery task(schedule/webhook/trigger_processing)              │
└─────────────────────────────────────────────────────────────────┘
   │
   ▼
1. 加载 AppTrigger
   ├─ conversation_key_mode / continuity_window_seconds
   └─ 默认值兜底

   ▼
2. 调 ConversationKeyResolver.resolve()
   ├─ plugin_response.conversation?  → 用之(provider 前缀)
   ├─ webhook extractor?              → jsonpath chain
   ├─ mode="trigger"?                 → f"trigger:{trigger.id}"
   └─ 兜底 → None

   ▼
3. 构造 TriggerContext(
     conversation_key=resolved,
     continuity_window_seconds=trigger.continuity_window_seconds or 1800,
     ...
   )

   ▼
4. SystemTriggeredSessionService.run(app_model, owner, context)
   ├─ (a) advisory lock(f"trigger:{trigger_id}")
   │      作用域:本事务内,串行化同 trigger 并发
   │
   ├─ (b) 反查(若 conversation_key 非 None)
   │      facade.find_session_by_conversation_key(
   │        scope="trigger", scope_id=trigger_id,
   │        conversation_key=..., within=context.continuity_window_seconds,
   │      ) → last_session_id | None
   │
   │      ├─ 返回 None → resume_outcome=failed_conversation_not_found
   │      └─ 异常 → resume_outcome=failed_runtime_error
   │
   ├─ (c) session_id = last_session_id or context.session_id or facade.create_session()
   │
   ├─ (d) facade.execute_run(session_id, RuntimeInput(text, blocking, ephemeral=True))
   │      → Node SessionGateway → 容器 SessionActor → SDK resume
   │
   │      ├─ ✓ resume 成功:
   │      │   resume_outcome = "success"(若 last_session_id )
   │      │                或 "failed_no_hint"(若 conversation_key=None)
   │      │
   │      ├─ ✗ SessionNotFoundError:
   │      │   resume_outcome = "failed_session_not_found"
   │      │   session_id = facade.create_session()
   │      │   再 execute_run(...)
   │      │
   │      ├─ ✗ TranscriptMissingError:
   │      │   resume_outcome = "failed_transcript_missing"
   │      │   session_id = facade.create_session()
   │      │   再 execute_run(...)
   │      │
   │      └─ ✗ 其它异常 → 上抛
   │
   └─ (e) WorkflowTriggerLog.insert(
            trigger_id=trigger_id,
            session_id=session_id,
            conversation_key=...,
            resume_attempted=last_session_id 尝试与否,
            resume_outcome=...,
            status="succeeded" / "failed",
            ...
          )
```

## 3. 关键状态机

### 3.1 conversation_key 解析

```
        ┌─────────────────────────────────────────┐
        │  ConversationKey 解析                  │
        └─────────────────────────────────────────┘
                          │
        ┌─────────────────┼─────────────────┬──────────────┐
        ▼                 ▼                 ▼              ▼
   plugin_response    extractor        mode="trigger"   兜底
   .conversation      (webhook only)                     │
        │                 │                 │             ▼
        │                 │                 │           None
        │                 │                 │        (每次新建)
        ▼                 ▼                 ▼
   f"{provider}::{key}"  extracted_string  f"trigger:{trigger_id}"
```

### 3.2 resume 结果

```
   conversation_key=None              conversation_key=<str>
        │                                  │
        ▼                                  ▼
   resume_attempted=False          resume_attempted=True
   resume_outcome=                       │
     "failed_no_hint"                   ▼
                                 反查 → last_session_id?
                                       │
                        ┌──────────────┼──────────────┐
                        ▼              ▼              ▼
                       None         session_id     失败/超窗
                        │              │              │
                  failed_conv      execute_run    failed_timeout
                  _not_found            │          _window
                                       │
                                resume ✓ / ✗ ?
                                       │
                            ┌──────────┼──────────┐
                            ▼          ▼          ▼
                          ✓success   ✗Session    ✗Transcript
                                      NotFound    Missing
                                          │          │
                                       降级新建   降级新建
                                          │          │
                                     failed_session failed_transcript
                                     _not_found     _missing
```

## 4. 异常流程

### 4.1 plugin 未返回 conversation

```
plugin_response.conversation = None
   ↓
resolver 走 webhook extractor / trigger mode / none
   ↓
若 trigger_type=plugin 且 mode=None → 兜底每次新建(行为与现状一致)
```

### 4.2 webhook extractor 全部落空

```
sources 全部返回 None / "" / object
   ↓
fallback="none"      → conversation_key = None → 每次新建
fallback="trigger"   → conversation_key = f"trigger:{trigger_id}"
fallback="new_session" → conversation_key = None,但打日志(extractor 失效)
```

### 4.3 并发同 trigger

```
task A                         task B
  │                              │
  ├─ advisory_lock(trigger_id)   ├─ advisory_lock(trigger_id)  ← 等待
  │  ├─ find_session()           │
  │  ├─ execute_run             │
  │  ├─ Log commit               │
  │  └─ release                  │
  │                              ├─ 拿到锁
  │                              ├─ find_session() → 看到 A 的 Log
  │                              │   → 拿到 A 的 session_id
  │                              ├─ execute_run
  │                              └─ Log commit
```

**关键**:串行化保证 B 总能看到 A 写的 Log,反查结果确定。

### 4.4 上次 succeeded 但 transcript 已被删/被回收

```
facade.find_session_by_conversation_key → "session_x"
   ↓
bridge.execute_run(session_x)
   ↓
runtime resume:
   ├─ SDK 查 cwd 下 transcript
   │   ├─ 不存在 → SessionNotFoundError
   │   ├─ 存在但 cwd 变了 → TranscriptMissingError
   │   └─ 存在 → resume 成功
   ▼
bridge 捕获异常 → resume_outcome 归因 → 降级 create_session
```

## 5. 锁与事务边界

### 5.1 advisory lock 范围

```
BEGIN;
  SELECT pg_advisory_xact_lock(hash("trigger:<trigger_id>"));

  反查 last_session_id

  facade.create_session() / execute_run()       ← 不持 DB 事务,但 advisory lock 还在

  WorkflowTriggerLog INSERT

COMMIT;                                          ← advisory lock 自动释放
```

**注意**:`execute_run` 进入 runtime 是 HTTP 调用,可能耗时长(几十秒~几分钟)。advisory lock 跨整个调用,意味着:
- 同 trigger 的并发触发会**严格串行**,QPS 上限受平均响应时间约束;
- 若 execute_run 抛 DeadlockDetected / LockTimeout,**事务回滚**,Log 不写,payload 重试由 Celery 决定。

### 5.2 Log 写入位置

Log 写入必须在 advisory lock 释放**之前**(同事务),否则下一个到来看不到。

## 6. 前端交互

### 6.1 配置表单

```
[Schedule / Webhook / Plugin]
─────────────────────────────
基本配置...

会话策略:
  (●) 每次新对话(默认)
  ( ) 同一对话       —— 本触发器所有触发进同一条会话
  ( ) 按字段分对话   —— 仅 webhook 可选

  [当"按字段分对话"且 trigger_type=webhook]
  字段提取(按序尝试):
    ① [body|header|query ▼] [字段路径或名称 input]
    ② ...
    [+ 添加]
  抽取失败时: (●)新建对话  ( )跳过  ( )用 trigger 主线

  [当 trigger_type=plugin]
  ⓘ 由插件决定。详见插件文档。

继续窗口: [1800 ▼] 秒(默认 30 分钟)
   —— 距离上次成功 trigger 超过此窗口即不再尝试续跑
```

### 6.2 历史列表

```
最近 10 次触发         [filter: status, resume]
───────────────────────────────────────────────
12:30:15  ✓成功   ✓续跑  [conversation: jdme::group:12345]  [session] 耗时 8s
11:45:03  ✓成功   —新建  [conversation: none]               [session] 耗时 12s
11:30:22  ✗失败   ⚠降级  failed_transcript_missing          [log]
11:15:08  ✓成功   ✓续跑  [conversation: webhook:t-99:12345] [session] 耗时 6s
```

**徽章颜色**:
- ✓续跑 → 绿
- ⚠降级 → 黄
- —新建 → 灰
- ✗失败 → 红

### 6.3 降级文案

按 `resume_outcome` 显示对应文案:

```
success                       → "已继续上次会话"
failed_no_hint                → "首次触发,无历史会话"
failed_conversation_not_found → "30 分钟内无相同会话,已新建"
failed_session_not_found      → "上次会话已结束(进程重启),已新建"
failed_transcript_missing     → "上次会话记录已丢失(容器重建),已新建"
failed_timeout_window         → "距上次触发超过 30 分钟,已新建"
failed_concurrency            → "并发冲突,请稍后重试"
failed_runtime_error          → "运行时错误,已新建"
skipped_by_user               → "您选择了新对话"
```

## 7. 关联文档

- PRD: [trigger-session-continuity](../02-PRD/trigger-session-continuity.md)
- TRD: [trigger-session-continuity](../03-TRD/trigger-session-continuity.md)
- 接口契约: [trigger-session-continuity](../05-接口与数据契约/trigger-session-continuity.md)
