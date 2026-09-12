> 状态: 已确认 | 日期: 2026-09-12

# Agent Permission HITL 决策记录

打通 Agent 运行时的权限控制与人机交互反向通道。本文记录本需求的关键取舍，供 PRD / TRD / 接口契约 / 实现反向引用。

## 关联文档

- 需求来源: [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)
- 上游决策: [agent-config-injection-decisions](./agent-config-injection-decisions.md)（决策 5 permission 菜单、消息链路缺口、安全三条）
- PRD: [agent-permission-hitl](../02-PRD/agent-permission-hitl.md)
- 后端 TRD: [agent-permission-hitl-backend](../03-TRD/agent-permission-hitl-backend.md)
- 前端 TRD: [agent-permission-hitl-frontend](../03-TRD/agent-permission-hitl-frontend.md)
- 集成 TRD: [agent-permission-hitl-integration](../03-TRD/agent-permission-hitl-integration.md)
- 接口契约: [agent-permission-hitl-session-contract](../05-接口与数据契约/agent-permission-hitl-session-contract.md)
- 测试验收: [agent-permission-hitl](../08-测试验收/agent-permission-hitl.md)

---

## 背景（代码核实口径 2026-09-12）

需求池最初的判断写于「Preview 已接线、Publish 未接线」时期。实现推进后，代码事实已变：

- **Preview 与 Published 共用同一套运行时**：`AgentSessionRuntimeFacade`（`api/core/agent_sdk/application/session_runtime/facade.py:68`），入口通过 `RuntimeRequest{principal, role}` 区分（`contracts.py:25`）。Preview 入口 `console/agent/preview_sessions.py`（Account 鉴权），Published 入口 `web/agent_sessions.py`（EndUser passport 鉴权）。
- **role-aware 配置解析已存在**：`RoleAwareRuntimeResolver`（`api/services/agent_runtime_resolver.py:47`），Preview 读 active snapshot、Published 读已发布 snapshot（`source_kind` 命名为 `frozen_snapshot`，但实际解析 `agent.active_config_snapshot_id`，发布后旧 session 静默用最新 active 配置）。
- **中性事件类型已预留 `interaction_required`**：`RuntimeEvent.type`（`contracts.py:75`），wire encoder 已识别但当前降级为 `system`（`api/controllers/common/agent_session_wire.py:26`）。
- **运行时仍固定 bypass**：`build_options` 硬编码 `permission_mode="bypassPermissions"`，`tools == allowed_tools`，未传 `can_use_tool`（`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:211`）。
- **配置里的 `permission_mode` 字段被静默丢弃**：`AgentSoulSdkConfig.permission_mode` 存了 `default/plan/acceptEdits`（`api/models/agent_config_entities.py:808`），但 `build_launch_options_config` 从未读它（`api/core/agent_sdk/config_injection.py:115`），因此从未进过容器。
- **AskUserQuestion / ExitPlanMode 被过滤**：在 `_DISABLED_TOOLS`（`claude_agent_sdk_runtime.py:113`），`_expand_tools` 强制剔除。
- **session 归属校验是空壳**：`PreviewAppScopedSessionOwnership.require()` 直接放行任何 session_id（`api/services/agent_session_ownership.py:20`），Preview / Published 共用；Published 无用户级 session 隔离。

**文档不等于代码事实**——实现前须回查上述文件与真实 0.2.152 wheel Probe。

---

## 决策 1：接入点在共享 Facade / Ports，不在单端 controller

**决策**：HITL 反向能力（interaction 事件、控制命令、回答端点）落在共享 `AgentSessionRuntimeFacade` 与其 Ports，Preview / Published 两 role 自动同时覆盖。两端 controller 只做鉴权入口 + principal 归一化 + 传输。

**理由**：Preview 与 Published 已经是同一套 use case。若只在 Preview controller 做，Published 终端用户立即处于 HITL 缺失态（run 挂起无法回答）。共享 Facade 一次实现两 role 生效，也避免两端事件/协议漂移。

**后果**：回答/控制端点需在 Console（Account）与 Web（EndUser）两侧各实现一个薄 controller，但业务逻辑只在 Facade 一处。

---

## 决策 2：命令分两类——控制命令 vs HITL 应答

**决策**：反向通道承载的动作分两类，共用传输链路（Browser → Console/Web → Node → Runner → SessionActor），但数据处理分开：

| 命令 | 类型 | 处理路径 |
|---|---|---|
| SendMessage | 消息 | SessionActor 命令队列 → SDK query |
| Stop | 控制 | SessionActor 命令队列 → SDK interrupt |
| **SetPermissionMode** | 控制 | SessionActor 命令队列 → SDK `set_permission_mode` |
| **SetModel** | 控制 | SessionActor 命令队列 → SDK `set_model` |
| **ResolveInteraction** | HITL 应答 | InteractionBroker → resolve pending future |

**理由**：控制命令是「用户主动命令 Agent」，fire-and-forget，无挂起请求可等；HITL 应答是「Agent 问用户，用户答」，必须 resolve 一个在途 `can_use_tool` future。两者语义不同，混用会导致回答被排到普通命令队列后、卡死正在等待 callback 的 run（死锁）。

**后果**：SessionActor 需新增控制命令分支 + 独立的 InteractionBroker（pending future map）。回答走旁路，不进普通命令 FIFO。

---

## 决策 3：统一交互管线，kind 分流（工具审批 / 问答 / 计划）

**决策**：工具审批、AskUserQuestion、ExitPlanMode 三者复用同一条交互管线，用 discriminated union 的 `kind` 字段分流，而非三套平行通道：

```
can_use_tool 挂起
  → interaction_required 事件（带 kind）
  → 前端按 kind 渲染
  → ResolveInteraction 回答（带 kind 对应 payload）
  → InteractionBroker resolve future
  → adapter 转成对应 PermissionResult
```

| kind | 出站 payload | 入站回答 | 转成的 PermissionResult |
|---|---|---|---|
| `tool_permission` | 工具名 / 输入 / 摘要 / title / display_name | allow \| deny | `Allow()` / `Deny(interrupt=?)` |
| `ask_question` | questions / options / multiSelect | 选中的 answers | `Allow(updated_input={原input + answers})` |
| `exit_plan` | 计划内容 | 批准 \| 拒绝 | `Allow()` / `Deny(保持计划)` |

**理由**：SDK 文档明确「需要用户交互的工具（AskUserQuestion 等）都 fall through 到 `can_use_tool`」（`docs/action/API文档/python.md:1129`）。三者本质同源。深模块：统一入口 + 统一出口，内部按 kind 分支。

**后果**：InteractionBroker 与 `interaction_required` 事件、ResolveInteraction 命令各只有一套，`kind` 分流。`ask_question` / `exit_plan` 的精确回答形态（updated_input 结构、ExitPlanMode 是否真走 callback）**必须靠真实 0.2.152 wheel Probe 冻结**，实现留 Probe 挂钩。

---

## 决策 4：审批权 = 当前接管者（最近发消息的人）

**决策**：不做用户级 session 归属隔离。审批权（谁能回答一个 interaction、谁能下发控制命令）跟随「当前接管者」——即该 session 上最近一次成功 SendMessage 的 principal。Preview / Published 同一套逻辑。

- **展示**：interaction 事件仍经 SSE 广播（机制不变），但事件携带接管者标识；前端按自身身份与该标识比对，**只有接管者渲染可操作的审批卡**，其他在线连接不显示可点按钮（可显示只读提示）。
- **鉴权**：回答 / 控制端点在可信边界（Console/Web controller + Facade）强制校验「提交者 == 当前接管者」，前端隐藏不算安全闸门。
- **判定位置**：接管者身份的判定留在控制面，绝不下放容器（容器不可信，bypass+Bash 可读）。
- **并发**：同一接管者多标签页 → 审批卡都显示，一次性幂等 resolve，先点生效，后点收到「已处理」。

**理由**：产品语义明确——「谁在跟 Agent 对话，谁审批」。绕开重的用户级 session 归属表（当前是空壳，且 Published 无用户隔离），用轻量「run/session → 接管者 principal」映射即可。解决了「B 接管 session 继续工作却无法审批」的断裂。

**后果 / 已知边界（知情接受）**：Published 下这是「活跃度跟随」，**不是安全隔离**——陌生 EndUser B 只要往 A 的 session 发一条消息即可成为接管者、夺得审批权。用户已明确「先不做用户级隔离」，故本项作为已知产品权衡记入安全边界，不作为阻塞。将来要真隔离，替换 ownership 实现即可，不影响本审批权机制。

**锚点精度**：审批权锚定「当前接管者」（最近发消息 principal）。并发 mid-turn 场景（A 触发 run、B 中途插消息）下，接管者更新为 B，A、B 均在线均收到卡、幂等先点生效——不追求「必须 run 发起者本人」，与产品「看谁接管」一致。

**存储**：控制面维护 `session → 当前接管者 principal`（Redis，最近一次 send 时更新），可逆、不碰 PG migration。

---

## 决策 5：permission_mode 两处都要做——启动注入 + 运行时切换

**决策**：

1. **启动注入**（前置）：打通配置里的 `permission_mode` → `LaunchOptionsConfig` → 容器 env → `build_options`，决定容器初始 mode。当前该字段被静默丢弃、恒 bypass，不打通则 `can_use_tool` 永不触发、审批 UI 无处弹。
2. **运行时切换**：用户从菜单主动切 mode（Manual / acceptEdits / Plan / Bypass 等），经 SetPermissionMode 控制命令 → SDK `set_permission_mode`。

**理由**：注入决定「哪些调用会掉进 HITL」，是交互能生效的前提；切换是用户运行中调整策略。两者都要，但**不是同一管线**：注入走 config_injection（启动配置，单向），切换走 SessionActor 命令队列（运行时控制）。硬合并会混淆分层。

**后果**：config_injection 与 build_options 补 permission_mode 透传；RuntimeSession port + adapter 新增 `set_permission_mode`。

**可选集合暂不按 role 区分（2026-09-12 补充决策）**：Preview 与 Published 共用 `default` / `acceptEdits` / `plan` / `bypassPermissions` 四项可信候选，两端均允许 bypass；Runner 通过 SDK `extra_args` 正式透传 `--allow-dangerously-skip-permissions`，容器需重建后能力才生效。SDK 类型中的 `auto` 依赖 CLI feature gate、模型识别和账户能力，在没有可靠能力探测前不进入菜单/API；`dontAsk` 同样不属于首批产品候选。ownership、takeover 与多租户校验不因候选统一而放宽。

---

## 决策 6：切换 × 挂起审批的竞态——串行排队，不自动批准

**决策**：存在 pending interaction 时，SetPermissionMode / SetModel 切换命令按 SessionActor 命令队列**串行排在其后**，不影响已挂起的 interaction。

- mode 切换只影响切换生效**之后**新产生的工具请求。
- 已挂起的 interaction 保持原状态，用户仍须显式 allow/deny/cancel。
- 绝不因为「切到 bypass」就自动批准已挂起的危险请求。

**理由**：用户切 mode 是想改之后的策略，不是想批当前这条命令。若切 bypass 自动放行挂起审批，等于冒批。串行排队让语义确定：先处理完/或让审批与切换按到达顺序串行，互不越权。

**后果**：切换命令入 SessionActor 命令队列（本就串行），InteractionBroker 的 pending future 不受切换直接影响。真实竞态行为（set_permission_mode 与挂起 callback 是否互相影响）**必须 Probe 验证**后冻结产品语义。

---

## 决策 7：pending interaction 按「发起时快照」判定，不随 drift 重算

**决策**：一个 interaction 挂起期间，若 Published 因重新发布导致配置 drift（`_maybe_refresh_on_drift`，`facade.py:189` 触发后台重建），该 interaction 的可选项 / 权限判定仍按**发起时的配置快照**处理，不用新配置重算。

**理由**：Published 不绑版本、会 drift 到最新配置（决策上游）。若挂起审批用新配置重算，会出现「用户看到的选项与实际生效的不一致」。发起时快照是唯一自洽的判定基准。

**后果**：interaction 请求需携带发起时的 config_identity（fingerprint / source_id），回答时按它校验。容器重建 / Runner 重启导致 pending future 丢失时，标记 `runtime_lost`，不伪造恢复（SSE 无 replay，进程内 future 不可跨重启恢复）。

---

## 决策 8：生命周期清理——所有终结路径都 resolve future

**决策**：以下路径必须终结所有 pending interaction，绝不泄漏 future 或留 UI 永久 pending：

- **Stop**：取消该 run 的所有 pending interaction（deny/cancel），最终仅一个 `agent_stopped` terminal。
- **Session close / Client disconnect / 容器重建 / Runner 重启**：pending future 标记 `runtime_lost` 或 cancelled；前端把对应审批卡标记 expired。
- **审批超时**：按平台策略 deny 或 cancel，绝不自动 allow。无 SDK 默认 TTL，broker 自管。
- **重复 / 过期 / 未知 request**：返回明确 domain error（already-resolved / expired / not-found），不错误 resolve 另一个请求。
- **callback 被 SDK 取消**（control_cancel_request / 协程取消）：从 pending registry 移除，不再发 permission response。

**理由**：`can_use_tool` 可并发（SDK 按 request_id 建独立 waiter），必须每请求独立 future + 精确关联（platform request_id + SDK tool_use_id）。任何一条终结路径漏 resolve 都会让 run 永久挂起。

**后果**：InteractionBroker 需覆盖全部终结路径的清理，SessionActor 的 Stop/close 逻辑扩展到 pending interaction。

---

## 决策 9：两个硬前置

**决策**：本需求有两个不可省略的前置：

1. **permission_mode 启动注入打通**（决策 5）——否则恒 bypass，`can_use_tool` 永不触发。
2. **接管者审批权模型**（决策 4，Redis 轻量版）——否则回答端点无法校验「谁能答」，Published 下审批可被任意 EndUser 冒批。

**不含**（后续独立项）：Published 用户级 session 隔离、service_api（API key 终端）的 HITL、projectSettings/userSettings 持久授权、跨 Runner 重启的 pending 持久恢复、`updated_permissions` 持久权限建议（首批只支持「本次」与「本会话」，持久化 destination 收窄为 session，不写 local/project/user settings）。

**理由**：这两项是 HITL 能真实生效且不产生安全洞的最小前置。其余是可增量、或涉及更大数据层改动的独立需求。

---

## 待 Probe 冻结项（明早真实模型执行）

以下行为不靠文档推断，必须在容器内真实 `claude-agent-sdk==0.2.152` wheel + 网关支持的 Claude model 上 Probe：

1. 非 allowed_tools 的危险工具确实进入 `can_use_tool`；allowed_tools 中的工具不进入；bypass 遮蔽 callback。
2. `PermissionResultAllow()` 保留原 input；`Allow(updated_input=...)` 改变执行输入。
3. `Deny(interrupt=False)` 仅拒工具、run 可继续；`Deny(interrupt=True)` 得 aborted terminal。
4. AskUserQuestion 经 `updated_input.answers` 返回单选 / 多选 / 自由文本。
5. ExitPlanMode 的真实回调 / 消息路径（是否走 can_use_tool、回答 payload 结构）。
6. `set_permission_mode` 活会话切换生效；与挂起审批并发的真实竞态（决策 6）。
7. `set_model` 活会话切换生效。
8. 并发两个 permission request 乱序回答按 tool_use_id 正确关联。
9. interrupt / disconnect 触发 callback cancellation，不再发 response，无 future/task 泄漏。

> 交接注记：一次实测因默认模型 `GPT-5.6-Sol-joybuilder` 被 CLI 报 unrecognized_model 未触发 callback，不可记为 HITL E2E 通过。正式 Probe 必须显式用网关支持的 Claude model。
