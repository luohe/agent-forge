> 状态: 已确认 | 日期: 2026-10-24

# TRD:触发器会话持续性(trigger-session-continuity)

技术落地方案。仅覆盖 P1;P2 的 runtime 改造(durable resume)独立成需求。

## 1. 范围

P1 只做**胶水层**改造:
- 平台:`TriggerInvokeEventResponse.conversation`(协议扩展)、`AppTrigger.conversation_key_*`(配置)、`TriggerContext.conversation_key`(链路)
- facade:`find_session_by_conversation_key`(P1 走 Log 反查)
- bridge:advisory lock + 反查 + resume 尝试 + 失败归因
- 前端:trigger-card 会话策略区 + 历史 badge + 降级文案

**不做**:
- runtime 的 `session_store → PG`(P2)
- transcript bind mount(P2)
- Catalog 的"按 key 反查 session"原语(P3)
- 具体插件(京 me 等)的 conversation 实现(独立 plugin 仓库任务)

## 2. 改动清单

| # | 位置 | 改动 | 风险 |
|---|---|---|---|
| 1 | `api/core/plugin/entities/request.py` | `TriggerInvokeEventResponse` 新增 `conversation` 字段;新模型 `TriggerConversation` | 低 |
| 2 | `api/models/trigger.py` | `AppTrigger` 新增 `conversation_key_mode` / `conversation_key_extractor` / `continuity_window_seconds` 三列 | 低 |
| 3 | migration | 新增上述三列,均 nullable 默认值 | 低 |
| 4 | `api/services/system_triggered_session_service.py` | `TriggerContext` 新增 `conversation_key`;`run()` 内加 advisory lock + facade 反查 + resume 尝试 | 中 |
| 5 | `api/services/agent_session_runtime_facade.py` 或新模块 | 新增 `find_session_by_conversation_key`(P1 实现读 Log) | 中 |
| 6 | `api/services/conversation_key_resolver.py`(新) | 统一 resolver 实现三个来源的优先序 | 中 |
| 7 | `api/tasks/{workflow_schedule,webhook,trigger_processing}_tasks.py` | 调用 resolver → 设置 `TriggerContext.conversation_key` → 传给 bridge | 低 |
| 8 | `api/models/trigger.py` `WorkflowTriggerLog` | 新增 `conversation_key` / `resume_attempted` / `resume_outcome` 三列 | 低 |
| 9 | migration | 新增上述三列 | 低 |
| 10 | `web/.../trigger-card*` | 配置 UI + 历史 badge + 降级文案 | 中 |

## 3. 关键设计

### 3.1 ConversationKeyResolver(决策 3)

```python
# api/services/conversation_key_resolver.py
from typing import Literal

class ConversationKeyResolver:
    """按优先级解析 conversation_key: plugin > extractor > trigger > none"""

    def resolve(
        self,
        *,
        trigger: AppTrigger,
        trigger_type: Literal["schedule", "webhook", "plugin"],
        plugin_response: TriggerInvokeEventResponse | None = None,
        webhook_data: WebhookData | None = None,
    ) -> str | None:
        # [1] Plugin 自治:provider 前缀 namespacing 防跨插件污染
        if trigger_type == "plugin" and plugin_response and plugin_response.conversation:
            raw = plugin_response.conversation.key
            provider = trigger.provider_name or "unknown"
            return f"{provider}::{raw}"

        # [2] Webhook extractor:按 sources 顺序尝试
        if trigger_type == "webhook" and trigger.conversation_key_mode == "extract":
            return self._extract(trigger.conversation_key_extractor, webhook_data)

        # [3] Trigger 主线
        if trigger.conversation_key_mode == "trigger":
            return f"trigger:{trigger.id}"

        # [4] 默认 None
        return None

    def _extract(
        self,
        spec: dict | None,
        webhook_data: WebhookData | None,
    ) -> str | None:
        """按 spec.sources 顺序尝试 jsonpath 抽取;落空按 spec.fallback 处理。"""
        if not spec or not webhook_data:
            return None
        for source in spec.get("sources", []):
            v = self._read_path(source, webhook_data)
            if isinstance(v, (str, int)) and v != "":
                return str(v)
        fb = spec.get("fallback", "none")
        if fb == "trigger":
            return f"trigger:{spec.get('trigger_id')}"
        return None  # fb="none" or fb="new_session"
```

### 3.2 TriggerContext 扩展

```python
# api/services/system_triggered_session_service.py:48
@dataclass(frozen=True)
class TriggerContext:
    trigger_type: Literal["schedule", "webhook", "plugin"]
    text: str
    metadata: dict[str, Any]
    session_id: str | None = None                   # 已有(由 bridge 决定 resume 还是新建)
    conversation_key: str | None = None             # 新增:由 resolver 决定
    continuity_window_seconds: int = 1800           # 新增:默认 30min
    timeout: float = 0.0
```

### 3.3 facade 反查接口

```python
# api/services/agent_session_runtime_facade.py
class AgentSessionRuntimeFacade:
    async def find_session_by_conversation_key(
        self,
        *,
        scope: Literal["trigger"],
        scope_id: str,                       # trigger_id
        conversation_key: str,
        tenant_id: str,
        app_id: str,
        within: timedelta,
    ) -> str | None:
        """按 conversation_key 反查最近 succeeded 的 session_id。
        P1 实现读 WorkflowTriggerLog;P3 chat 通道复用时,实现可切换为读 Catalog。"""
        cutoff = datetime.utcnow() - within
        row = (
            self._session.query(WorkflowTriggerLog.session_id)
            .filter(
                WorkflowTriggerLog.tenant_id == tenant_id,
                WorkflowTriggerLog.app_id == app_id,
                WorkflowTriggerLog.trigger_id == scope_id,
                WorkflowTriggerLog.conversation_key == conversation_key,
                WorkflowTriggerLog.status == WorkflowTriggerStatus.SUCCEEDED,
                WorkflowTriggerLog.finished_at >= cutoff,
            )
            .order_by(WorkflowTriggerLog.finished_at.desc())
            .first()
        )
        return row[0] if row else None
```

### 3.4 bridge 改造(SystemTriggeredSessionService.run)

```python
# api/services/system_triggered_session_service.py:213
class SystemTriggeredSessionService:
    async def run(self, app_model, account, trigger_context: TriggerContext) -> TriggerRunResult:
        trigger_id = trigger_context.metadata.get("trigger_id")

        # 1. advisory lock 串行化(决策 6)
        async with self._pg_advisory_lock(f"trigger:{trigger_id}"):
            # 2. 反查 last session(若 conversation_key 提供)
            last_session_id: str | None = None
            resume_attempted = False
            resume_outcome: str | None = None

            if trigger_context.conversation_key:
                resume_attempted = True
                try:
                    last_session_id = await self._facade.find_session_by_conversation_key(
                        scope="trigger",
                        scope_id=trigger_id,
                        conversation_key=trigger_context.conversation_key,
                        tenant_id=str(app_model.tenant_id),
                        app_id=str(app_model.id),
                        within=timedelta(seconds=trigger_context.continuity_window_seconds),
                    )
                    if last_session_id is None:
                        resume_outcome = "failed_conversation_not_found"
                except Exception:
                    resume_outcome = "failed_runtime_error"

            if not resume_attempted:
                resume_outcome = "failed_no_hint"

            # 3. 决定用哪个 session_id 去 runtime
            session_id_to_use = last_session_id or trigger_context.session_id
            # 若 last_session_id 有,resolver 通过 TriggerContext.session_id 传递给 runtime

            # 4. 调 runtime
            runtime_request = _system_runtime_request(app_model, account)
            if session_id_to_use is None:
                session_id_to_use = (await self._facade.create_session(runtime_request)).session_id

            try:
                execution = await self._facade.execute_run(
                    runtime_request,
                    session_id_to_use,
                    RuntimeInput(
                        client_message_id=str(uuid4()),
                        text=trigger_context.text,
                        response_mode="blocking",
                        ephemeral=True,
                    ),
                )
                # ... 消费到 terminal ...
                resume_outcome = (
                    "success" if last_session_id else resume_outcome or "failed_no_hint"
                )
            except SessionNotFoundError:
                # runtime 找不到上次 session:降级新建
                resume_outcome = "failed_session_not_found"
                session_id_to_use = (await self._facade.create_session(runtime_request)).session_id
                execution = await self._facade.execute_run(...)
                # ... 再消费 ...
            except TranscriptMissingError:
                resume_outcome = "failed_transcript_missing"
                # 同样降级新建
            except Exception as e:
                resume_outcome = "failed_runtime_error"
                raise

            # 5. 落 Log(含审计字段)
            log = WorkflowTriggerLog(
                ...,
                conversation_key=trigger_context.conversation_key,
                resume_attempted=resume_attempted,
                resume_outcome=resume_outcome,
            )
```

### 3.5 PG advisory lock 实现

```python
# api/libs/pg_lock.py(可能已存在,否则新增)
from contextlib import asynccontextmanager
import hashlib

@asynccontextmanager
async def pg_advisory_xact_lock(session: AsyncSession, key: str):
    # PG advisory lock 是 64-bit int,把 string key 哈希一下
    lock_id = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)
    await session.execute(text(f"SELECT pg_advisory_xact_lock({lock_id})"))
    yield
    # xact lock 在事务提交时自动释放
```

## 4. 数据流(P1 完整链路)

```
[schedule/webhook/plugin 触发]
   │
   ▼
Celery task(schedule/webhook/trigger_processing)
   ├─ 加载 AppTrigger
   ├─ 调 ConversationKeyResolver.resolve()
   │   ├─ plugin → response.conversation.key + provider 前缀
   │   ├─ webhook → extractor(spec, webhook_data)
   │   └─ schedule → 若 mode="trigger" → f"trigger:{trigger.id}"
   ├─ 构造 TriggerContext(conversation_key=<resolved>, ...)
   ▼
SystemTriggeredSessionService.run()
   ├─ pg_advisory_xact_lock(f"trigger:{trigger_id}")
   ├─ facade.find_session_by_conversation_key(conversation_key, within=30min)
   │   → 返回 last_session_id 或 None
   ├─ session_id = last_session_id or facade.create_session()
   ├─ facade.execute_run(RuntimeInput, session_id)
   │   → Node SessionGateway → 容器 SessionActor → SDK runtime
   │   → SDK resume 或 create
   ├─ 捕获异常 → 归因到 resume_outcome
   ├─ 失败降级:NEW_SESSION
   ▼
WorkflowTriggerLog 写入(session_id, conversation_key, resume_attempted, resume_outcome, ...)
   ▼
trigger-card 历史渲染
```

## 5. 失败归因路径

| 异常/状态 | resume_outcome |
|---|---|
| `conversation_key=None` | `failed_no_hint` |
| facade 反查返回 None | `failed_conversation_not_found` |
| facade 反查返回 sid 但 runtime resume 抛 SessionNotFound | `failed_session_not_found` |
| runtime resume 抛 TranscriptMissing | `failed_transcript_missing` |
| 反查的 finished_at 超过 within 窗口 | `failed_timeout_window` |
| advisory lock 等超时(罕见) | `failed_concurrency` |
| 其它 runtime 异常 | `failed_runtime_error` |
| 用户显式选择"新建" | `skipped_by_user` |

## 6. 非功能需求

### 6.1 兼容性

- `AppTrigger.conversation_key_mode=NULL` → 行为完全不变;
- `TriggerInvokeEventResponse` 旧字段不变,`conversation` 默认 None;
- resolver 兜底为 None,与现状完全一致。

### 6.2 安全

- provider 前缀 namespacing(决策 9);
- webhook extractor 仅 jsonpath,不允许 lambda(决策 10);
- conversation_key 不透传到 prompt;
- Log 表的 conversation_key 不做 PII 处理,假定插件作者返回的 key 已是稳定标识。

### 6.3 性能

- Log 索引:`(trigger_id, conversation_key, status, finished_at desc)`,P1 新增列时同时建;
- advisory lock 与反查同事务,无跨进程同步成本。

### 6.4 可观测

- 每次触发必写 Log;
- resume_outcome 枚举完整覆盖失败原因;
- 前端 trigger 历史按 outcome 显示徽章。

## 7. Test Plan(摘要)

详见 [08-测试验收/trigger-session-continuity](../08-测试验收/trigger-session-continuity.md)。

1. resolver 优先序单元测试(plugin/extractor/trigger/none 各分支);
2. facade 反查 SQL 正确性(时间窗口、status 过滤、conversation_key 匹配);
3. bridge advisory lock 并发测试(同 trigger 5 并发);
4. resume 失败降级测试(伪 session_id、删除 transcript 文件、超窗口);
5. 兼容性测试:存量 trigger 不配置 conversation_key_mode,行为不变;
6. 端到端 schedule/webhook/plugin 三源接入测试。

## 8. Migration

### 8.1 AppTrigger

```sql
ALTER TABLE app_triggers
  ADD COLUMN conversation_key_mode VARCHAR(32) NULL DEFAULT NULL,
  ADD COLUMN conversation_key_extractor JSONB NULL,
  ADD COLUMN continuity_window_seconds INT NULL DEFAULT NULL;
```

### 8.2 WorkflowTriggerLog

```sql
ALTER TABLE workflow_trigger_logs
  ADD COLUMN conversation_key VARCHAR(255) NULL,
  ADD COLUMN resume_attempted BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN resume_outcome VARCHAR(32) NULL;

CREATE INDEX idx_workflow_trigger_logs_conversation_resume
  ON workflow_trigger_logs (trigger_id, conversation_key, status, finished_at DESC);
```

## 9. 关联文档

- 需求池: [trigger-session-continuity](../01-需求池/trigger-session-continuity.md)
- PRD: [trigger-session-continuity](../02-PRD/trigger-session-continuity.md)
- ADR: [trigger-session-continuity-decisions](../10-决策记录/trigger-session-continuity-decisions.md)
- 接口契约: [trigger-session-continuity](../05-接口与数据契约/trigger-session-continuity.md)
- 交互流程: [trigger-session-continuity](../06-交互与流程/trigger-session-continuity.md)
- 任务拆解: [trigger-session-continuity](../07-任务拆解与排期/trigger-session-continuity.md)
- 测试验收: [trigger-session-continuity](../08-测试验收/trigger-session-continuity.md)
