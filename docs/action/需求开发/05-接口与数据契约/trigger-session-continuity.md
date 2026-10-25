> 状态: 已确认 | 日期: 2026-10-24

# 接口与数据契约:trigger-session-continuity

覆盖 AppTrigger 配置字段、TriggerInvokeEventResponse 协议、内部 TriggerContext、WorkflowTriggerLog 审计列、facade 反查接口。

## 1. 数据模型

### 1.1 AppTrigger 表(扩展)

| 字段 | 类型 | null | 默认 | 说明 |
|---|---|---|---|---|
| `conversation_key_mode` | VARCHAR(32) | Y | NULL | `"none"` / `"trigger"` / `"extract"`;NULL 视为 `none` |
| `conversation_key_extractor` | JSONB | Y | NULL | webhook extractor 配置(决策 10 DSL) |
| `continuity_window_seconds` | INT | Y | NULL | 反查窗口秒数;NULL 视为 1800(30min) |

**约束**:
- `conversation_key_mode="extract"` 仅 `trigger_type="webhook"` 有效;
- `conversation_key_extractor` 必须符合 webhook extractor DSL;
- `continuity_window_seconds > 0`。

### 1.2 WorkflowTriggerLog 表(扩展)

| 字段 | 类型 | null | 默认 | 说明 |
|---|---|---|---|---|
| `conversation_key` | VARCHAR(255) | Y | NULL | 本次触发的 conversation_key(namespaced) |
| `resume_attempted` | BOOLEAN | N | FALSE | 是否尝试过 resume |
| `resume_outcome` | VARCHAR(32) | Y | NULL | 见 §3 枚举 |

**索引**:

```sql
CREATE INDEX idx_workflow_trigger_logs_conversation_resume
  ON workflow_trigger_logs (trigger_id, conversation_key, status, finished_at DESC);
```

## 2. Plugin 协议扩展

### 2.1 TriggerInvokeEventResponse(扩展)

```python
class TriggerInvokeEventResponse(BaseModel):
    variables: Mapping[str, Any] = Field(default_factory=dict)
    cancelled: bool = False
    conversation: TriggerConversation | None = None    # 新增
```

### 2.2 TriggerConversation(新)

```python
class TriggerConversation(BaseModel):
    """
    插件告诉平台:这次事件应归入哪条对话主线。
    平台完全不认识 key 的业务语义,只做反查/绑定。
    """
    key: str                              # 插件决定的对话锚点,如 "jdme:group:12345"
    continue_hint: bool = True            # False=插件明确要新建,跳过 resume
    metadata: dict[str, Any] = {}         # UI 展示辅助(标题/分类/成员数等)
```

### 2.3 兼容性

- 旧插件不返回 `conversation`,resolver 拿不到 key,平台走"每次新对话";
- 新插件返回 `conversation.key`,resolver 反查;
- 平台对 `conversation.key` 做 provider 前缀 namespacing:`f"{provider_id}::{key}"`,防跨插件污染;
- `continue_hint=False`:平台**仍写 Log**,但跳过 resume 尝试,直接新建。

## 3. resume_outcome 枚举

| 值 | 含义 | 触发条件 |
|---|---|---|
| `success` | 续跑成功 | runtime resume 返回正常 |
| `failed_no_hint` | 未尝试 | conversation_key=None |
| `failed_conversation_not_found` | conversation_key 在窗口内无对应 Log | 反查返回 None |
| `failed_session_not_found` | runtime 侧查无此 session | resume 抛 SessionNotFound |
| `failed_transcript_missing` | transcript 文件丢失 | resume 抛 TranscriptMissing |
| `failed_timeout_window` | 上次 succeeded 距现在超过 within | 反查的 finished_at 超窗 |
| `failed_concurrency` | advisory lock 超时 | PG lock wait timeout |
| `failed_runtime_error` | 其它 runtime 错误 | 未识别的 resume 异常 |
| `skipped_by_user` | 用户显式选择新建 | UI 提供"强制新建"按钮触发 |

## 4. 内部值对象

### 4.1 TriggerContext(扩展)

```python
@dataclass(frozen=True)
class TriggerContext:
    trigger_type: Literal["schedule", "webhook", "plugin"]
    text: str
    metadata: dict[str, Any]
    session_id: str | None = None                # 已有
    conversation_key: str | None = None          # 新增:namespaced
    continuity_window_seconds: int = 1800        # 新增
    timeout: float = 0.0
```

**注意**:`session_id` 字段保留(向后兼容),其取值改为"由 bridge 根据 conversation_key 反查结果 + fallback 决定"。

### 4.2 Webhook Extractor DSL

```python
# conversation_key_extractor 字段的 JSONB 结构
{
    "sources": [
        {"type": "body",   "path": "ticket.id"},
        {"type": "header", "name": "x-slack-channel"},
        {"type": "query",  "name": "issue_id"}
    ],
    "fallback": "none",          # "none" | "trigger" | "new_session"
    "template": "{{1}}::{{2}}"   # 可选,组合多个抽取结果
}
```

**执行规则**:
- 按 sources 顺序尝试,第一个**非空且为 string/number** 的值取胜;
- object / array / null / "" 视为落空,继续下一个 source;
- 全部落空按 fallback 处理;
- 抽取时值透传 string 化,不做任何加工。

### 4.3 facade 反查接口

```python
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
    """P1 实现读 WorkflowTriggerLog;未来可切换读 Catalog。"""
```

**实现细节**:
- 必须在事务内调用(与 advisory lock 配合);
- 索引 `(trigger_id, conversation_key, status, finished_at desc)`;
- 时间窗口 `within` 由 trigger 的 `continuity_window_seconds` 决定。

## 5. API Surface

本需求**不新增**任何对外 HTTP API。

变更仅在:
- App 内部模型(AppTrigger/WorkflowTriggerLog)
- 平台与 plugin daemon 的内部协议(TriggerInvokeEventResponse)
- 平台与 runtime 的内部接口(AgentSessionRuntimeFacade)

**前端读取** trigger 历史的现有 Console API 已经能透出 WorkflowTriggerLog 字段,新增列顺水推舟出现在响应里,无需新增 endpoint。

## 6. Migration

### 6.1 up

```sql
-- AppTrigger table
ALTER TABLE app_triggers
  ADD COLUMN conversation_key_mode VARCHAR(32) NULL DEFAULT NULL,
  ADD COLUMN conversation_key_extractor JSONB NULL,
  ADD COLUMN continuity_window_seconds INT NULL DEFAULT NULL;

-- WorkflowTriggerLog table
ALTER TABLE workflow_trigger_logs
  ADD COLUMN conversation_key VARCHAR(255) NULL,
  ADD COLUMN resume_attempted BOOLEAN NOT NULL DEFAULT FALSE,
  ADD COLUMN resume_outcome VARCHAR(32) NULL;

-- 反查索引
CREATE INDEX idx_workflow_trigger_logs_conversation_resume
  ON workflow_trigger_logs (trigger_id, conversation_key, status, finished_at DESC);
```

### 6.2 down

```sql
DROP INDEX IF EXISTS idx_workflow_trigger_logs_conversation_resume;

ALTER TABLE workflow_trigger_logs
  DROP COLUMN IF EXISTS resume_outcome,
  DROP COLUMN IF EXISTS resume_attempted,
  DROP COLUMN IF EXISTS conversation_key;

ALTER TABLE app_triggers
  DROP COLUMN IF EXISTS continuity_window_seconds,
  DROP COLUMN IF EXISTS conversation_key_extractor,
  DROP COLUMN IF EXISTS conversation_key_mode;
```

## 7. 关联文档

- 需求池: [trigger-session-continuity](../01-需求池/trigger-session-continuity.md)
- PRD: [trigger-session-continuity](../02-PRD/trigger-session-continuity.md)
- ADR: [trigger-session-continuity-decisions](../10-决策记录/trigger-session-continuity-decisions.md)
- TRD: [trigger-session-continuity](../03-TRD/trigger-session-continuity.md)
