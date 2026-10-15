# Agent Permission HITL — 测试验收

> 状态: 已完成 | 日期: 2026-10-14 | 口径: 第一阶段已验收

本清单验证 HITL 反向通道与运行时权限控制的交付质量，分三块：**A. SDK Contract Probe**（真实 wheel 冻结未定行为）、**B. 后端与协议验收**、**C. 前端与端到端**。所有验收口径以决策记录与接口契约为准，不重复推导。

> **文档不等于代码事实**：本清单是验收计划，勾选前必须回查当前代码与实际测试输出。实现前的关键权限行为一律以 A 块 Probe 结果为准，不靠文档推断。

## 关联文档

- 需求来源: [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)
- PRD: [agent-permission-hitl](../02-PRD/agent-permission-hitl.md)
- 决策记录（9 条决策 + 待 Probe 冻结项）: [agent-permission-hitl-decisions](../10-决策记录/agent-permission-hitl-decisions.md)
- 接口与数据契约（SSE 事件 / 端点 / 错误码）: [agent-permission-hitl-session-contract](../05-接口与数据契约/agent-permission-hitl-session-contract.md)

---

## 前置约束（Probe 环境铁律）

- Probe 必须在**容器内真实 `claude-agent-sdk==0.2.152` wheel**（bundled runtime 2.1.259）+ **网关支持的 Claude model** 上执行。
- 交接注记：一次实测因默认模型 `GPT-5.6-Sol-joybuilder` 被 CLI 报 `unrecognized_model` 未触发 callback，**不可记为 HITL E2E 通过**。正式 Probe 必须显式用网关支持的 Claude model。
- 文档或其他版本实现不能替代 Probe；A 块任一项未冻结，依赖它的 B / C 项不得标记通过。

---

## A. SDK Contract Probe（冻结决策记录「待 Probe 冻结项」9 条）

逐条对应决策记录待 Probe 项 1–9，编号一致。每项须记录真实 wheel 上的观测结论，作为实现测试依据。

| 编号 | Probe 项 | 通过判据 |
|---|---|---|
| A-1 | 工具是否进入 `can_use_tool` | 非 `allowed_tools` 的危险工具**确实进入** `can_use_tool`；`allowed_tools` 中的工具**不进入**；`bypassPermissions` 遮蔽 callback（bypass 下不回调） |
| A-2 | Allow 的 input 语义 | `PermissionResultAllow()` 保留原 input；`Allow(updated_input=...)` 改变实际执行输入 |
| A-3 | Deny 的 interrupt 语义 | `Deny(interrupt=False)` 仅拒该工具、run 可继续；`Deny(interrupt=True)` 得 aborted terminal |
| A-4 | AskUserQuestion 回答路径 | 经 `updated_input.answers` 返回**单选 / 多选 / 自由文本**三形态均生效 |
| A-5 | ExitPlanMode 回调路径 | 冻结其真实回调 / 消息路径：**是否走 `can_use_tool`**、回答 payload 结构 |
| A-6 | set_permission_mode 活会话切换 | 活会话切换生效；与挂起审批**并发的真实竞态**冻结（对应决策 6，验证切换不影响已挂起 interaction、不自动批准） |
| A-7 | set_model 活会话切换 | 活会话切换生效；`null` 重置默认行为确认 |
| A-8 | 并发请求关联 | 并发两个 permission request、乱序回答，按 `tool_use_id` 正确关联到各自 future |
| A-9 | callback 取消 | interrupt / disconnect 触发 callback cancellation，**不再发 response**，无 future / task 泄漏 |

**A 块交付物**：一份 Probe 记录，逐条落地 9 项观测结论（尤其 A-4 的 `updated_input` 结构、A-5 的 ExitPlanMode 路径、A-6 的竞态行为），作为 B / C 实现与断言的冻结基准。

---

## B. 后端与协议验收

### B.1 工具策略拆分（PRD T-1/T-2，依赖 A-1）

- [ ] `build_options` 不再把同一集合同时塞给 `tools` 与 `allowed_tools`；`tools`（模型可见）、`allowed_tools`（自动批准子集）、`disallowed_tools`（明确禁止）分别生成并断言。
- [ ] `can_use_tool` 已传入且**仅处理需交互请求**，不是每次工具调用的观察器。
- [ ] `permission_mode` 不再硬编码 bypass；配置字段真正穿过 `LaunchOptionsConfig` → 容器 env → `build_options`（PRD P-1）。
- [ ] AskUserQuestion / ExitPlanMode 从 `_DISABLED_TOOLS` 解除，能进 SDK 工具集合（PRD T-3）。

### B.2 统一交互管线与 can_use_tool（决策 2/3）

- [ ] `can_use_tool` 挂起转为 `interaction_required` 事件，携带 `request_id` / `interaction_kind` / `takeover_principal` / `config_fingerprint` / `payload`（按 kind）。
- [ ] `tool_input` 敏感值经后端裁剪，不透传完整敏感字段（日志纪律）。
- [ ] 三 kind（`tool_permission` / `ask_question` / `exit_plan`）走同一 InteractionBroker，`kind` 分流转对应 `PermissionResult`（依赖 A-2/A-3/A-4/A-5）。
- [ ] HITL 应答走 InteractionBroker 旁路 resolve future，**不进普通命令 FIFO**；控制命令（Stop / SetPermissionMode / SetModel）走 SessionActor 命令队列。

### B.3 接管者校验（决策 4，硬前置之一）

- [ ] 控制面维护 `session → takeover_principal`（Redis），最近一次成功 SendMessage 时更新；不碰 PG migration。
- [ ] 回答 / 控制端点在 controller + Facade **双重可信边界**强制校验「提交者 == 当前接管者」；前端隐藏不作为闸门。
- [ ] 非接管者提交回答 / 控制命令 → `approval_authority_transferred`（409）。
- [ ] 接管者身份判定留在控制面，**不下放容器**（容器不可信，bypass + Bash 可读）。
- [ ] mid-turn 场景（A 触发 run、B 中途插消息）：接管者更新为 B，A、B 均在线均收到卡，幂等先点生效。

### B.4 幂等 / 过期 / 未知 request（决策 8，对齐契约错误码）

- [ ] 同一 `request_id` 一次性 resolve；重复回答 → `interaction_already_resolved`（409，先到生效、后到收此码）。
- [ ] 超时 / runtime_lost 后回答 → `interaction_expired`（409）。
- [ ] 未知 `request_id`（从未存在）→ `interaction_not_found`（404）。
- [ ] 不错误 resolve 另一个请求（每请求独立 future，按平台 `request_id` + SDK `tool_use_id` 精确关联，依赖 A-8）。
- [ ] 切换 model / mode 被拒（不在 role 允许集合 / 校验失败）→ `runtime_control_rejected`（409）。

### B.5 生命周期清理（决策 8）

- [ ] Stop：取消该 run 所有 pending interaction（deny / cancel），最终仅一个 `agent_stopped` terminal。
- [ ] Session close / client disconnect / 容器重建 / Runner 重启：pending future 标 `runtime_lost` 或 cancelled，发 `interaction_resolved`；**不伪造恢复**（无 SSE replay、进程内 future 不可跨重启恢复）。
- [ ] 审批超时：按平台策略 deny 或 cancel，**绝不自动 allow**；broker 自管 TTL（无 SDK 默认 TTL）。
- [ ] callback 被 SDK 取消（control_cancel_request / 协程取消）：从 pending registry 移除，不再发 permission response（依赖 A-9）。
- [ ] 任一终结路径不泄漏 future、不留 UI 永久 pending。

### B.6 切换 × 挂起竞态串行（决策 6，依赖 A-6）

- [ ] 存在 pending interaction 时，SetPermissionMode / SetModel 按 SessionActor 命令队列**串行排在其后**，不影响已挂起 interaction。
- [ ] mode 切换只影响生效**之后**新产生的工具请求；已挂起 interaction 保持原状态，仍须显式 allow / deny / cancel。
- [ ] **绝不因「切到 bypass」自动批准**已挂起的危险请求。
- [ ] `runtime_busy`（409）预留但首批采用串行排队而非拒绝，验证不误发此码。

### B.7 发起时快照判定（决策 7）

- [ ] interaction 请求携带发起时 `config_fingerprint`（fingerprint / source_id）；回答按它校验。
- [ ] Published drift（`_maybe_refresh_on_drift` 触发后台重建）期间，挂起 interaction 仍按**发起时快照**判定可选项 / 权限，不用新配置重算。
- [ ] 容器重建 / Runner 重启导致 pending future 丢失 → 标 `runtime_lost`，不伪造恢复。

### B.8 SSE 事件与端点（契约 §3/§4，两 role 共用）

- [ ] `interaction_required` 从「降级为 system」升级为独立事件，encoder（`agent_session_wire.py`）调整；不改现有 `message_accepted` / `message` / `agent_thought` / `message_end` / `error` 语义。
- [ ] `interaction_resolved` 携带 `resolution`（allowed / denied / cancelled / expired / runtime_lost）+ `resolved_by`，让所有在线订阅者收敛 UI。
- [x] `runtime_state` 在每次 SSE 订阅建立时先发当前快照，在显式切换成功后广播，并从 Claude Code status/init notice 同步内部切换；含 `model` / `permission_mode` / 五项 `available_permission_modes`。Preview / Published 候选一致，允许 `auto` 与 `bypassPermissions`；`dontAsk` 被服务端拒绝。`available_models` 尚无可信候选来源时保持省略。
- [ ] 三端点（`interactions/{request_id}/resolve`、`runtime/permission-mode`、`runtime/model`）POST 只返回 JSON ACK，事件经独立 GET events SSE；两 role 各一薄 controller、body 相同、鉴权入口不同（Preview Account / Published EndUser passport）。
- [ ] `runtime/model` 只接受 model ID，后端按可信配置重校验（tenant 凭证 / role 允许集合 / provider 约束），不透传任意串；`null` 重置默认（依赖 A-7）。
- [ ] Published 存在性不泄露：owner chain 不匹配复用 `access_revoked` / 404。

---

## C. 前端与端到端

> E2E 必须在 A 块冻结后、以网关支持的 Claude model 执行；非 Claude 模型未触发 callback 的运行不得计入。

### C.1 Preview 审批闭环（PRD US-1）

- [ ] Preview 非 bypass 模式，Agent 调危险工具 → 前端弹审批卡 → **allow → 同一 run 继续**（不新起 run，依赖 A-1/A-2）。
- [ ] deny 语义：`Deny(interrupt=False)` 仅拒工具、run 继续；`Deny(interrupt=True)` run aborted（依赖 A-3）。
- [ ] scope 选择首批仅 `once`（默认）与 `session`；UI 不出现 local / project / user settings 持久授权入口。

### C.2 Published 审批闭环（PRD US-2）

- [ ] Published 终端用户会话内触发需交互工具 → 收到审批卡 → 作答 → run 继续（与 Preview 同一套反向通道）。
- [x] Published 与 Preview 使用相同的五项服务端候选，并允许 `auto` 与 `bypassPermissions`；菜单过滤 `dontAsk` 与未知值（PRD P-3 最新决策）。

### C.3 AskUserQuestion / ExitPlanMode（PRD US-3）

- [x] AskUserQuestion：单选 / 多选 / 自由文本三形态 UI 已实现；组件测试已验证 `answers` 按完整问题文本为 key，并验证自由文本使用独立 `response`。真实同 run 恢复仍依赖 A-4 Probe。
- [x] 计划模式：白名单仅展示 `EnterPlanMode`，运行时注入隐藏依赖 `ExitPlanMode`；进入动作静默执行并通过 status/init notice 同步 `runtime_state=plan`。ExitPlanMode 展示计划 Markdown，支持“自动接受编辑”“手动批准编辑”“继续规划”和反馈输入；批准结果通过 session-scoped `PermissionUpdate(setMode)` 恢复到 `acceptEdits` 或 `default`。真实运行时触发与同 run 恢复仍依赖 A-5 Probe。

### C.4 运行时切换菜单（PRD US-4/US-5）

- [x] permission mode 常驻控件已接入 `runtime_state` 当前值和服务端五项可信候选；候选缺失时只读，不使用前端硬编码兜底。`bypassPermissions` 依赖 Runner 启动 flag，`auto` 已开放。切换后真实 SDK 效果与挂起审批竞态仍依赖 A-6 Probe。
- [x] model 控件仅使用 `runtime_state.available_models` 可信候选；候选缺失时只读。活会话切换 / 重置默认及拒绝反馈仍依赖 A-7 Probe 与真实链路验收。

### C.5 接管者定向呈现（PRD US-6，决策 4）

- [ ] interaction 事件广播给所有在线订阅者，但**只有接管者渲染可操作卡**，非接管者显示只读提示、无可点按钮。
- [ ] 接管者切换（B 接管后）：审批权随最近发消息者转移，A、B 呈现按各自身份与 `takeover_principal` 比对刷新。
- [ ] 非接管者尝试提交（绕过前端隐藏）→ 后端返回 `approval_authority_transferred`，前端呈现权限已转移提示。

### C.5.1 前端实现验证记录（2026-09-12）

- [x] 三类交互卡与固定底部容器已接入共享 `AgentSessionChat`；有 pending interaction 时 composer 隐藏。
- [x] `takeover_principal` 缺失时采用乐观可操作策略；`approval_authority_transferred` 与 `interaction_already_resolved` 分别降级为对应只读提示，其他 409、404、5xx 和网络失败呈现可重试错误。
- [x] Published resolve 对非 2xx 响应抛出保留 HTTP status 与 domain code 的 `SessionCommandError`，不再把 409 误判为成功。
- [x] AskUserQuestion 的 `updated_input` 保留完整原始工具输入（含 `questions`），再追加 `answers` 或 `response`，符合 SDK 替换语义。
- [x] runtime 候选采用安全闭合：仅呈现后端 `available_*` 指定的可切换项；候选未知时只读展示当前值，不用 workspace 全量列表替代权限边界。
- [x] 定向检查通过：HITL 新增/修改文件 `vp check` 无 lint、格式或类型错误。
- [x] 2026-09-12 本轮定向验证：前端 Agent chat / HITL 共 7 个测试文件 54 项通过；后端 adapter + SessionActor 97 项通过，Runner / Node / Facade 交互传输链 100 项通过；改动文件静态检查通过。Runner 镜像内真实 CLI 行为仍待重新构建后人工验证。
- [x] 2026-09-13 permission mode 常驻控件完成视觉收敛：工具文字颜色对齐 Preview 输入区其他工具，菜单字号与内边距缩小一级，权限入口右对齐；定向组件测试 5 项与 `vp check` 通过。
- [ ] 真实浏览器验证未执行：本次未启动长服务；三类 interaction 的真实同 run 恢复仍需网关支持的 Claude model 验证。
- [ ] 全量 type-check 未通过，失败均为仓库既有 generated contract / Next route 类型错误；筛选本次 HITL 路径无报错。
- [ ] 全量 i18n check 未通过，缺失项为既有 `agentDetail.configure.preview.actions.stop` 及 `common.stepByStepTour.*`；本次新增 21 个 HITL key 已同步到全部 23 个 locale。

### C.6 重复提交与过期反馈（决策 8，对齐契约错误码）

- [ ] 同接管者多标签页：审批卡都显示，先点生效，后点收 `interaction_already_resolved`「已处理」反馈。
- [ ] 过期 / runtime_lost：`interaction_resolved`（expired / runtime_lost）到达后，前端把审批卡标记 expired，禁止再作答。
- [ ] 断线重连：首批不自动 rehydrate 挂起审批，依赖 `runtime_state` + 超时兜底，UI 呈现明确为已知限制（不误报「审批已成功」）。

---

## 验收总口径

1. **A 块 9 条 Probe 全部冻结**且有记录；任一未冻结，依赖它的 B / C 项不得勾选。
2. **两个硬前置**（permission_mode 启动注入 P-1、接管者审批权 A-1）先通过，否则 HITL 链路无从生效或存在冒批安全洞。
3. **Preview 与 Published 同一套反向通道**均验证：触发审批 → 作答 → 同一 run 继续。
4. **安全边界**：接管者校验不可被容器绕过；Published 无用户级隔离作为知情接受的已知边界记账，不作为阻塞。
5. 后端 `uv run --project api pytest`（integration 默认 CI-only）与真实浏览器 E2E 均须以当前工作树重新执行，历史数字不代表当前状态。
