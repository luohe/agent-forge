> 状态: 已完成 | 日期: 2026-10-15 | 事实校准: 2026-10-15

# Agent Permission HITL — 接口与数据契约

本契约定义 HITL 反向通道的 SSE 事件、控制/回答端点、请求与响应模型、错误码。是前后端的共同锚点。扩展现有 [Session 接口与数据契约](./claude-agent-sdk-client-migration-session-contract.md)，不复制其已有内容。

## 关联文档

- 决策记录: [agent-permission-hitl-decisions](../10-决策记录/agent-permission-hitl-decisions.md)
- 需求来源: [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)
- 现有 Session 契约: [claude-agent-sdk-client-migration-session-contract](./claude-agent-sdk-client-migration-session-contract.md)
- 后端 TRD: [agent-permission-hitl-backend](../03-TRD/agent-permission-hitl-backend.md)
- 前端 TRD: [agent-permission-hitl-frontend](../03-TRD/agent-permission-hitl-frontend.md)

---

## 1. 范围

新增能力，两 role（Preview / Published）共用同一套：

- **控制命令**：SetPermissionMode、SetModel（Stop 已存在）。
- **HITL 应答**：ResolveInteraction（工具审批 / 问答 / 计划确认，kind 分流）。
- **新 SSE 事件**：`interaction_required`（升级现有降级为 system 的占位）、`interaction_resolved`、`runtime_state`。

传输仍分两请求：POST 只返回 JSON ACK，事件经独立 GET events SSE（沿用现有约定，不改）。

---

## 2. 标识

| 字段 | 所属 | 说明 |
|---|---|---|
| `request_id` | 平台 | 一个 interaction 的平台标识；回答按它路由。平台生成，与 SDK `tool_use_id` 一一映射。 |
| `tool_use_id` | SDK | SDK 回调携带；平台内部关联用，不必暴露给前端逻辑（可作诊断）。 |
| `interaction_kind` | 平台 | `tool_permission` \| `ask_question` \| `exit_plan`。 |
| `takeover_principal` | 平台 | 当前接管者标识（actor_type + actor_id 派生的不透明串）；前端比对自身身份决定是否渲染可操作卡。 |
| `config_fingerprint` | 平台 | interaction 发起时的配置指纹；回答按发起时快照校验（决策 7）。 |

`session_id` / `run_id` / `sequence` / `sdk_session_id` 沿用现有 envelope 定义。

---

## 3. SSE 事件（在现有事件词表上新增）

现有：`message_accepted` / `message` / `agent_thought` / `message_end` / `error` / `system`。新增：

### 3.1 `interaction_required`

Agent 在某 run 中触发了一个需要用户交互的请求。

```json
{
  "event": "interaction_required",
  "session_id": "…",
  "run_id": "…",
  "sequence": 42,
  "request_id": "ir_9f...",
  "interaction_kind": "tool_permission",
  "takeover_principal": "eu:2b8c...",
  "config_fingerprint": "cf_7a...",
  "payload": { }
}
```

`payload` 按 `interaction_kind`：

- `tool_permission`：`{ "tool_name", "tool_input", "title", "display_name", "description", "blocked_path", "suggestions_available": bool }`
  - `tool_input` 可能含敏感值，后端负责裁剪（不透传完整敏感字段，见后端 TRD 日志纪律）。
- `ask_question`：`{ "questions": [ { "question", "header", "options": [ { "label", "description" } ], "multiSelect": bool } ] }`
- `exit_plan`：`{ "plan": "<markdown>" }`

### 3.2 `interaction_resolved`

一个 interaction 已被回答 / 取消 / 过期，用于让所有在线订阅者收敛 UI（含非接管者的只读提示）。

```json
{
  "event": "interaction_resolved",
  "session_id": "…",
  "run_id": "…",
  "sequence": 43,
  "request_id": "ir_9f...",
  "resolution": "allowed | denied | cancelled | expired | runtime_lost",
  "resolved_by": "eu:2b8c..."
}
```

### 3.3 `runtime_state`

会话当前运行时状态（模型、permission mode），在 init、切换成功后发出，供前端菜单回显当前值。

```json
{
  "event": "runtime_state",
  "session_id": "…",
  "sequence": 44,
  "payload": {
    "model": "claude-sonnet-5",
    "permission_mode": "default",
    "available_permission_modes": ["default", "acceptEdits", "plan", "auto", "bypassPermissions"],
    "available_models": ["claude-sonnet-5", "claude-opus-5"]
  }
}
```

`runtime_state` 在每次 SSE 订阅建立时先发送当前快照，并在 mode/model 切换成功后广播。`available_permission_modes` 对 Preview / Published 一致，是会话中可以切到的模式：`default`、`acceptEdits`、`plan`、`auto`、`bypassPermissions`。`bypassPermissions` 依赖 Runner 启动时透传 `--allow-dangerously-skip-permissions`。

`dontAsk` 不在这个菜单里。它只作为保存的启动默认值，存在 `AgentSoulSdkConfig.permission_mode`（`LaunchPermissionMode`）。未设置时容器仍回退到 `bypassPermissions`；存下来的默认值是 `"default"`。以 `dontAsk` 启动的会话，`permission_mode` 可以是 `dontAsk`，用户能切走，但不能在会话中再切回去。`available_models` 仍只可来自后端可信配置，未知时省略而非由前端猜测。

---

## 4. 回答与控制端点

两 role 各一套薄 controller，body 相同，鉴权入口不同。路径前缀：Preview = `console/api/agent/{agent_id}/preview/sessions/{session_id}`；Published = `api/agent/sessions/{session_id}`。

### 4.1 回答 interaction

```text
POST  {prefix}/interactions/{request_id}/resolve
```

请求（按 kind）：

```json
// tool_permission
{ "kind": "tool_permission", "decision": "allow" | "deny", "interrupt": false, "reason": "", "scope": "once" | "session" }
// ask_question
{ "kind": "ask_question", "answers": { "<question>": "<selected>" | ["<multi>"] } }
// exit_plan
{ "kind": "exit_plan", "decision": "approve" | "reject", "reason": "" }
```

- `scope`：首批仅 `once`（本次）与 `session`（本会话，SDK suggestion 的 destination 收窄为 session，不写 local/project/user settings）。默认 `once`。
- 响应：`{ "accepted": true, "request_id": "…", "resolution": "allowed|denied" }`。

### 4.2 切换 permission mode

```text
POST  {prefix}/runtime/permission-mode
{ "client_request_id": "uuid", "mode": "default" | "acceptEdits" | "plan" | "auto" | "bypassPermissions" }
→ { "accepted": true }
```

### 4.3 切换 model

```text
POST  {prefix}/runtime/model
{ "client_request_id": "uuid", "model": "claude-sonnet-5" | null }
→ { "accepted": true }
```

`null` = 重置为默认。model 只接受 ID，后端按可信配置重新校验（tenant 凭证 / role 允许集合 / provider 约束），不透传任意串。

---

## 5. 错误码

| code | HTTP | 含义 |
|---|---:|---|
| `interaction_not_found` | 404 | request_id 未知（从未存在）。 |
| `interaction_already_resolved` | 409 | 已被回答（幂等：先到生效，后到收此码）。 |
| `interaction_expired` | 409 | 已超时 / runtime_lost，不能再回答。 |
| `approval_authority_transferred` | 409 | 提交者非当前接管者（审批权已转移）。 |
| `runtime_control_rejected` | 409 | 切换 model/mode 被拒（不在 role 允许集合 / 校验失败）。 |
| `runtime_busy` | 409 | （可选）切换在不允许的运行态被拒；首批采用「串行排队」而非拒绝，此码预留。 |
| 复用 `app_instance_*` | 409 | 实例不可用 / 初始化 / 维护，沿用现有语义。 |
| 复用 `access_revoked` / 404 | 404 | owner chain 不匹配；Published 存在性不泄露。 |

---

## 6. 接管者与鉴权（决策 4）

- 回答 / 控制端点在 controller + Facade 强制校验 `提交者 principal == 当前接管者`。
- 接管者 = 该 session 最近一次成功 SendMessage 的 principal，控制面维护 `session → takeover_principal`（Redis）。
- 非接管者提交 → `approval_authority_transferred`。
- Published 无用户级隔离，接管者是「活跃度跟随」而非安全隔离（已知边界，见决策 4）。

---

## 7. 生命周期与语义（决策 7/8）

- pending interaction 按 `config_fingerprint`（发起时）判定，不随 drift 重算。
- Stop / close / disconnect / 容器重建 / Runner 重启：pending 标 `cancelled` / `runtime_lost`，发 `interaction_resolved`，前端标 expired。
- 无 SSE replay：断线重连后 SSE 不补发历史 interaction；重连后若仍有 pending，依赖 `runtime_state` + 后续 `interaction_required` 的再次可见性（首批：重连不自动 rehydrate 挂起审批，超时兜底 —— 明确为已知限制）。
- 回答幂等：`request_id` 一次性 resolve，重复返回 `interaction_already_resolved`。

---

## 8. 与现有契约的关系

- 不改现有 `message_accepted` / `message` / `agent_thought` / `message_end` / `error` 语义与字段。
- `system` 事件保留；`interaction_required` 从「降级为 system」升级为独立事件（`agent_session_wire.py` encoder 调整）。
- POST-ACK + 独立 GET-events 的两请求模型不变。
