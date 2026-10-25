> 状态: 已确认 | 日期: 2026-10-24

# 架构设计:trigger-session-continuity

P1 机制层在 Agent 平台的位置、模块边界、依赖方向。

## 1. 架构位置

```
                ┌───────────────────────────────────────┐
                │   前端 (web)                          │
                │   - trigger-card 会话策略区           │
                │   - 历史 badge + 降级文案             │
                └───────────────────┬───────────────────┘
                                    │ 读取 AppTrigger / WorkflowTriggerLog
                                    ▼
┌──────────────────────────────────────────────────────────────────────┐
│   Console API(api/controllers/console)                              │
│   - 存量 trigger CRUD,无需新增 endpoint                              │
│   - 历史列表顺水推舟暴露新列                                           │
└───────────────────────────────┬──────────────────────────────────────┘
                                ▼
┌──────────────────────────────────────────────────────────────────────┐
│   触发源 Celery Tasks                                                │
│   - tasks/workflow_schedule_tasks.py                                │
│   - tasks/webhook_tasks.py                                          │
│   - tasks/trigger_processing_tasks.py                               │
│   职责:加载 AppTrigger → 调 resolver → 构造 TriggerContext          │
└───────────────────────────────┬──────────────────────────────────────┘
                                ▼
        ┌───────────────────────────────────────────────┐
        │   ConversationKeyResolver(新)                │
        │   api/services/conversation_key_resolver.py  │
        │                                               │
        │   优先序:                                    │
        │   1) plugin_response.conversation.key        │
        │      (provider 前缀 namespacing)              │
        │   2) webhook extractor (jsonpath)            │
        │   3) mode == "trigger"                       │
        │   4) 兜底 None                                │
        └───────────────────────┬───────────────────────┘
                                ▼
┌──────────────────────────────────────────────────────────────────────┐
│   SystemTriggeredSessionService(bridge)                             │
│   api/services/system_triggered_session_service.py                  │
│                                                                      │
│   run():                                                             │
│   1) pg_advisory_xact_lock(trigger_id)                              │
│   2) facade.find_session_by_conversation_key()                      │
│   3) session_id = last_session_id or create_session()               │
│   4) facade.execute_run(...)                                        │
│   5) 异常归因 → resume_outcome                                       │
│   6) WorkflowTriggerLog 写入                                          │
└───────────────────────────────┬──────────────────────────────────────┘
                                ▼
        ┌───────────────────────────────────────────────┐
        │   AgentSessionRuntimeFacade                   │
        │   api/services/agent_session_runtime_facade.py │
        │                                                │
        │   P1 新增方法:                                │
        │   find_session_by_conversation_key()           │
        │     ↑ P1 实现读 WorkflowTriggerLog             │
        │     ↑ P3 可切换读 Catalog                      │
        │                                                │
        │   既有方法复用:                                │
        │   create_session / execute_run                 │
        └───────────────────────┬───────────────────────┘
                                ▼
        ┌───────────────────────────────────────────────┐
        │   Node SessionGateway                         │
        │   → 容器 SessionActor → Claude SDK runtime    │
        │   _resolve_create_or_resume 已有                │
        └───────────────────────────────────────────────┘
```

## 2. 模块边界

| 模块 | 职责 | 不做什么 |
|---|---|---|
| ConversationKeyResolver | 把"这次触发归哪条对话"解析为 conversation_key | 不知道 session 是什么;不认识运行时 |
| TriggerContext | 跨层值对象,resolver → bridge → facade | 不持久化 |
| AgentSessionRuntimeFacade | 提供 `find_session_by_conversation_key` 查询能力;屏蔽 Log/Catalog 实现 | 不评判 resume 是否成功 |
| SystemTriggeredSessionService | bridge 编排:lock + 反查 + resume 尝试 + 失败归因 + Log | 不认识 extractor;不认识 plugin |
| WorkflowTriggerLog | append-only 审计源,承载 resume 归因 | 不是 session catalog,不查"当前活跃 session" |

## 3. 依赖方向

```
resolver(纯函数)─────────────────────────────┐
                                              │
tasks ──→ resolver                            │
   │                                          │
   └──→ bridge                                │
         │                                    │
         ├──→ facade.find_session_by_…(新) ──┘
         │
         ├──→ facade.create_session / execute_run(已有)
         │
         └──→ WorkflowTriggerLog
```

**约束**:
- resolver **不依赖** facade 或 Log;它是纯函数,接收 trigger/event/webhook_data,返回 key;
- bridge **依赖** facade 接口,**不**直接访问 Log;
- facade 内部 P1 用 Log 实现,P3 用 Catalog 实现,**接口对外不变**;
- 前端**只**读 Console API,不直接读 Log。

## 4. 跨进程一致性

### 4.1 advisory lock 选型

- 用 `pg_advisory_xact_lock`,**不**用 Redis 锁;
- 锁与 Log 写入同事务,保证下一个并发能看到本次 Log;
- 锁粒度 = trigger_id(fine-grained enough);若未来 conversation_key 维度并发问题显现,P2 再考虑细化。

### 4.2 时间窗

- 反查窗口由 AppTrigger.continuity_window_seconds 决定,默认 1800;
- 窗口在 facade 内执行(`finished_at >= now() - within`);
- 时钟一致性:全用 DB server time(`now()`),不用应用层 time.time()。

### 4.3 runtime resume 侧

- runtime SDK 的 `_resolve_create_or_resume` 已存在,只依赖 session_id 与 cwd;
- 跨进程/跨容器 resume 失败由 bridge 异常归因 + 降级处理,**不改变** SDK 行为;
- durable resume 是 P2 的事,P1 不引入。

## 5. 数据契约

详见 [05-接口与数据契约/trigger-session-continuity](../05-接口与数据契约/trigger-session-continuity.md),关键点:

- `AppTrigger.conversation_key_mode` / `conversation_key_extractor` / `continuity_window_seconds`;
- `WorkflowTriggerLog.conversation_key` / `resume_attempted` / `resume_outcome`;
- `TriggerInvokeEventResponse.conversation` (Plugin 协议扩展);
- `TriggerConversation { key, continue_hint, metadata }`。

## 6. 与既有 ADR 的兼容

| ADR | 关系 | 说明 |
|---|---|---|
| [agent-session-management-decisions](../10-决策记录/agent-session-management-decisions.md) 决策 13 | 兼容 | Log.conversation_key 是引用,不是映射表;不建 binding 表 |
| 决策 14(resume 用最新配置) | 兼容 | 本需求不改 resume 配置选择;反查仅返回 session_id,runtime 仍按"最新配置"执行 |
| [trigger-agent-runtime-bridge-decisions](../10-决策记录/trigger-agent-runtime-bridge-decisions.md) | 兼容 | 本需求沿用 bridge 模式,在 bridge 内增加 advisory lock 与反查调用,不改变 bridge 责任定位 |
| [agent-session-reclaim-decisions](../10-决策记录/agent-session-reclaim-decisions.md) | 不冲突 | idle_reclaim/stray_reclaim 与本需求的 conversation_key 反查独立;resume 失败归因已经覆盖"被回收"情形 |

## 7. 不在 P1 范围内

- runtime 的 `session_store → PG`(独立需求);
- transcript bind mount(独立需求);
- Catalog 的"按 scope/key 反查 session"原语(P3);
- per_event_source / per_user 高阶分流(待 P1 验证后);
- chat 与 trigger 通道统一(独立需求);
- 京 me 等具体插件 conversation 实现(独立 plugin 仓库任务)。

## 8. 关联文档

- 需求池: [trigger-session-continuity](../01-需求池/trigger-session-continuity.md)
- PRD: [trigger-session-continuity](../02-PRD/trigger-session-continuity.md)
- TRD: [trigger-session-continuity](../03-TRD/trigger-session-continuity.md)
- 接口契约: [trigger-session-continuity](../05-接口与数据契约/trigger-session-continuity.md)
- 交互流程: [trigger-session-continuity](../06-交互与流程/trigger-session-continuity.md)
- 任务拆解: [trigger-session-continuity](../07-任务拆解与排期/trigger-session-continuity.md)
- 测试验收: [trigger-session-continuity](../08-测试验收/trigger-session-continuity.md)
- ADR: [trigger-session-continuity-decisions](../10-决策记录/trigger-session-continuity-decisions.md)
