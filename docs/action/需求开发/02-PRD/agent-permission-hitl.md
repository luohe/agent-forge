# Agent Permission HITL — PRD

> 状态: 已完成 | 日期: 2026-10-14 | 口径: 第一阶段已验收

打通 Agent 运行时的权限控制与人机交互反向通道：让工具审批、AskUserQuestion、ExitPlanMode 三类需要用户决定的 SDK 请求能送到前端、由当前接管者作答并回到同一在途 run；同时开放运行时切换 permission mode / model。本 PRD 把[决策记录](../10-决策记录/agent-permission-hitl-decisions.md)的 9 条取舍翻译成产品验收口径，不重复技术推导。

## 关联文档

- 需求来源: [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)
- 决策记录（9 条决策 + 待 Probe 冻结项）: [agent-permission-hitl-decisions](../10-决策记录/agent-permission-hitl-decisions.md)
- 接口与数据契约（SSE 事件 / 端点 / 错误码）: [agent-permission-hitl-session-contract](../05-接口与数据契约/agent-permission-hitl-session-contract.md)
- 上游需求（第一刀边界，本需求从中拆出）: [agent-config-injection](./agent-config-injection.md)
- 上游决策: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（决策 5 permission 菜单、消息链路缺口、安全三条）
- 测试验收: [agent-permission-hitl](../08-测试验收/agent-permission-hitl.md)

---

## 1. 目标与背景

### 一句话

Preview 与 Published 暂时使用同一组平台 permission 模式候选；当 SDK 真正需要交互时，把工具审批 / AskUserQuestion / ExitPlanMode 送到前端、由当前接管者作答，并把答复交还同一在途 run，同时支持运行时热切 mode / model。

### 优先级

**P0（独立架构级需求）**——与 permission 强绑定，从 Config Injection 第一刀拆出，不属于其完成口径，也不得反向改写其完成口径。

### 背景（代码核实口径 2026-09-12）

- Preview 与 Published **已共用同一套运行时** `AgentSessionRuntimeFacade`，入口以 `RuntimeRequest{principal, role}` 区分；role-aware 配置解析已存在（决策 1）。
- 运行时仍**固定 bypass**：`build_options` 硬编码 `permission_mode="bypassPermissions"`、`tools == allowed_tools`、未传 `can_use_tool`；配置里的 `permission_mode` 字段被静默丢弃、从未进容器。因此当前链路**没有任何真实审批点**。
- `AskUserQuestion` / `ExitPlanMode` 当前在工具策略中被过滤，不会进 SDK 启动工具集合。
- 中性事件类型 `interaction_required` 已预留但降级为 `system`；session 归属校验是空壳（放行任何 session_id），Published 无用户级隔离。

**为什么 permission 与 HITL 必须同批**：一旦从 bypass 切到会要求用户决定的模式，SDK 才会调用 `can_use_tool` 并挂起等待；若没有反向通道接住回调，同一 run 会永久挂起，发新消息只形成新命令、无法回答原请求。所以必须先完成并验证 HITL，才能开放需要交互的 permission 配置。

> **文档不等于代码事实**——实现前须回查上述文件与真实 `claude-agent-sdk==0.2.152` wheel Probe。

---

## 2. 用户故事

- **US-1（编辑者在 Preview 审批）**：作为编辑者，当我在 Preview 以非 bypass 模式测试、Agent 要用危险工具时，我希望前端弹出审批卡让我批准 / 拒绝，批准后**同一个 run 继续**、拒绝后按语义停或继续，而不是会话卡死。
- **US-2（终端用户在 Published 审批）**：作为 Published 终端用户，当 Agent 触发需要交互的工具时，我希望在我的会话里看到审批请求并作答，run 随即继续——Preview 与 Published 是同一套反向通道，Published 不再处于「审批缺失、run 挂起无法回答」的断裂态。
- **US-3（问用户 / 计划确认）**：作为正在对话的用户，当 Agent 调用 AskUserQuestion（单选 / 多选 / 自由文本）或 ExitPlanMode（计划待批）时，我希望看到问题或计划并作答，答复被带回同一 run，而不是默默流过、我无从回应。
- **US-4（运行时切换 permission mode）**：作为正在对话的用户，我希望能从菜单主动把权限模式切到 default / plan / acceptEdits 等（Preview 编辑者范围更宽、含调试用 mode），切换只影响之后新产生的工具请求，不冒批当前挂起的审批。
- **US-5（运行时切换 model）**：作为正在对话的用户，我希望能从菜单主动切换当前会话使用的模型（或重置为默认），切换在活会话内生效。
- **US-6（接管者定向呈现）**：作为 session 上的一名在线连接者，我希望只有「当前接管者」（最近发消息的人）看到可操作的审批卡并能作答，其他在线连接看到只读提示而非可点按钮，避免多人抢答与越权。

---

## 3. 关键产品语义（必须一致遵守）

1. **审批权 = 当前接管者**：谁在该 session 上**最近一次成功 SendMessage**，谁就有审批权与控制命令下发权（回答 interaction、切 mode / model）。不做用户级 session 归属隔离，用轻量「session → 接管者 principal」映射（Redis，可逆、不碰 PG migration）。Preview / Published 同一套逻辑。展示层广播事件给所有在线订阅者，但只有接管者渲染可操作卡；鉴权在可信边界（Console/Web controller + Facade）强制校验「提交者 == 当前接管者」，前端隐藏不算安全闸门。判定留在控制面，绝不下放容器。
2. **三种交互统一管线，kind 分流**：工具审批、AskUserQuestion、ExitPlanMode 复用**同一条**交互管线（`can_use_tool` 挂起 → `interaction_required` 事件 → 前端按 kind 渲染 → ResolveInteraction 回答 → resolve future → 转对应 PermissionResult），用 discriminated union 的 `kind`（`tool_permission` / `ask_question` / `exit_plan`）分流，而非三套平行通道。
3. **首批持久化只支持 once / session**：审批 scope 首批仅「本次」（`once`）与「本会话」（`session`）。SDK suggestion 的持久化 destination 收窄为 session，**不写 local / project / user settings**；`updated_permissions` 持久权限建议不在首批。
4. **Published 无用户级隔离是已知边界**：Published 下「接管者」是**活跃度跟随，不是安全隔离**——陌生 EndUser 只要往他人 session 发一条消息即可成为接管者、夺得审批权。用户已明确「先不做用户级隔离」，此项作为知情接受的产品权衡记入安全边界，不作为阻塞；将来要真隔离，替换 ownership 实现即可，不影响本审批权机制。

---

## 4. 功能范围与验收标准

> 每项标注对应决策号（决策记录 D1–D9）。控制命令与 HITL 应答共用传输链路但数据处理分开（D2）。

### 4.1 permission_mode 两处接线（D5，硬前置之一）

| 编号 | 功能 | 验收标准 |
|---|---|---|
| P-1 | 启动注入 | 打通配置 `permission_mode` → `LaunchOptionsConfig` → 容器 env → `build_options`，决定容器初始 mode；`build_options` 不再硬编码 bypass；不打通则 `can_use_tool` 永不触发、审批 UI 无处弹 |
| P-2 | 运行时切换 mode | 菜单主动切 mode 经 SetPermissionMode 控制命令 → SDK `set_permission_mode`，活会话生效；只影响之后新产生的工具请求 |
| P-3 | 统一可信候选 | Preview 与 Published 暂时使用相同的服务端候选：`default` / `acceptEdits` / `plan` / `bypassPermissions`；两端都允许 bypass。SDK 类型中的 `auto` 依赖 CLI gate，当前不进入菜单/API；`dontAsk` 同样不属于产品候选 |

### 4.2 工具策略正确拆分（D9 前置能力）

| 编号 | 功能 | 验收标准 |
|---|---|---|
| T-1 | 三集合分离 | 不再把同一集合同时塞给 `tools` 与 `allowed_tools`；分别生成 `tools`（模型可见）、`allowed_tools`（自动批准子集）、`disallowed_tools`（明确禁止） |
| T-2 | can_use_tool 只处理需交互 | `can_use_tool` 仅当权限判定仍需交互时回调，不是每次工具调用的观察器；bypass 下遮蔽 callback |
| T-3 | 解禁 AskUserQuestion / ExitPlanMode | 二者从 `_DISABLED_TOOLS` 解除过滤，能进 SDK 工具集合、触发交互 |

### 4.3 HITL 反向全链路（D1/D2/D3）

| 编号 | 功能 | 验收标准 |
|---|---|---|
| H-1 | 共享 Facade 接入 | interaction 事件、控制命令、回答端点落共享 Facade / Ports，Preview / Published 两 role 自动同时覆盖；两端 controller 仅做鉴权入口 + principal 归一化 + 传输 |
| H-2 | 统一交互管线 | `can_use_tool` 挂起转 `interaction_required`（带 kind + 接管者标识 + config 指纹），前端按 kind 渲染，ResolveInteraction 回答转对应 PermissionResult；InteractionBroker 持 pending future map，回答走旁路不进普通命令 FIFO |
| H-3 | 三 kind 回答形态 | `tool_permission`→allow/deny（`Allow()` / `Deny(interrupt=?)`）；`ask_question`→选中 answers（`Allow(updated_input)`）；`exit_plan`→批准/拒绝；精确形态以 Probe 冻结为准 |
| H-4 | 新 SSE 事件 | `interaction_required` 从降级为 system 升级为独立事件；新增 `interaction_resolved`（收敛所有在线订阅者 UI）与 `runtime_state`（回显当前 model / mode 及可选集合） |
| H-5 | 回答与控制端点 | 两 role 各一薄 controller（body 相同、鉴权入口不同）：`interactions/{request_id}/resolve`、`runtime/permission-mode`、`runtime/model`；POST 只返回 JSON ACK，事件经独立 GET events SSE |

### 4.4 model 运行时切换（D2）

| 编号 | 功能 | 验收标准 |
|---|---|---|
| MD-1 | 切换 model | SetModel 控制命令 → SDK `set_model`，活会话生效；`null` = 重置默认；只接受 model ID，后端按可信配置重校验（tenant 凭证 / role 允许集合 / provider 约束），不透传任意串 |

### 4.5 审批权与并发（D4/D6）

| 编号 | 功能 | 验收标准 |
|---|---|---|
| A-1 | 接管者校验 | 回答 / 控制端点在 controller + Facade 强制校验「提交者 == 当前接管者」；非接管者提交返回 `approval_authority_transferred`（409） |
| A-2 | 同接管者多标签 | 多标签页都显示审批卡，一次性幂等 resolve，先点生效、后点收「已处理」 |
| A-3 | 切换 × 挂起竞态 | 存在 pending interaction 时，SetPermissionMode / SetModel 按 SessionActor 命令队列**串行排队**，不影响已挂起 interaction；**绝不因切到 bypass 就自动批准**挂起的危险请求 |

### 4.6 生命周期与判定基准（D7/D8）

| 编号 | 功能 | 验收标准 |
|---|---|---|
| L-1 | 发起时快照判定 | pending interaction 按发起时 `config_fingerprint` 判定，Published drift 后不用新配置重算 |
| L-2 | 全终结路径清理 | Stop / session close / disconnect / 容器重建 / Runner 重启 / 超时 均终结所有 pending future（deny / cancel / `runtime_lost`），前端标 expired；**超时绝不自动 allow**；不泄漏 future、不留 UI 永久 pending |
| L-3 | 幂等 / 过期 / 未知 | 重复回答 → `interaction_already_resolved`；超时 / runtime_lost → `interaction_expired`；未知 request_id → `interaction_not_found`；不错误 resolve 另一请求 |

---

## 5. 边界

### 5.1 做什么

- permission_mode 启动注入 + 运行时切换（Preview / Published 暂时共用四项可信候选）。
- 工具三集合正确拆分、`can_use_tool` 接线、AskUserQuestion / ExitPlanMode 解禁。
- 工具审批 / 问答 / 计划确认统一管线（kind 分流）与全链路回答。
- 运行时切换 model。
- 接管者审批权模型（Redis 轻量版）与定向呈现。
- 首批持久化 scope：`once` / `session`。

### 5.2 不做（后续独立项，勿在本期实现）

| 不做项 | 原因 / 归属 |
|---|---|
| Published 用户级 session 隔离 | 决策 4 已知边界，知情接受；替换 ownership 实现即可，不影响本审批权机制 |
| service_api（API key 终端）的 HITL | 后续独立项，本期只覆盖 Preview（Account）+ Published（EndUser passport） |
| projectSettings / userSettings 持久授权 | 首批持久化 destination 收窄为 session，不写 local / project / user settings |
| 跨 Runner 重启的 pending 持久恢复 | 无 SSE replay、进程内 future 不可跨重启恢复；重启标 `runtime_lost`，不伪造恢复 |
| `updated_permissions` 持久权限建议 | 首批只支持「本次」与「本会话」 |
| 断线重连自动 rehydrate 挂起审批 | 首批依赖 `runtime_state` + 超时兜底，明确为已知限制 |
| L1/L2 结构化配置注入、Publish 数据层、thinking 透出、复活旧 Workflow pending 字段 | 已由上游需求承接或明确不做 |

---

## 6. 依赖与前提

### 6.1 两个硬前置（D9，不可省略）

1. **permission_mode 启动注入打通**（D5 / 本 PRD P-1）——否则运行时恒 bypass，`can_use_tool` 永不触发，审批 UI 无处弹，整条 HITL 链路无从生效。
2. **接管者审批权模型**（D4 / 本 PRD A-1，Redis 轻量版）——否则回答端点无法校验「谁能答」，Published 下审批可被任意 EndUser 冒批。

> 这两项是 HITL 能真实生效且不产生安全洞的最小前置；缺任一即为阻塞。

### 6.2 其他前提

- 依赖共享运行时 `AgentSessionRuntimeFacade` 与 role-aware resolver 已落地（Config Injection 第一刀已交付）。
- SDK 锁定 `claude-agent-sdk==0.2.152`（bundled runtime 2.1.259）。0.2.140 起 string prompt 可与 `can_use_tool` 共用控制通道，SDK 前置已满足；但产品 HITL 未实现，**关键权限行为不靠文档推断，实现前必须对本地 wheel + 网关支持的 Claude model 做 Probe**（见测试验收 A 块）。
- model 切换依赖 tenant 凭证 / role 允许集合 / provider 约束的可信校验链（复用现有凭证解析）。

---

## 7. 验收方式

- **SDK Contract Probe**：容器内真实 0.2.152 wheel + 网关支持的 Claude model，冻结决策记录「待 Probe 冻结项」9 条；默认非 Claude 模型报 unrecognized_model 未触发 callback 的情况不得记为 HITL E2E 通过。
- **后端单测**（仓库根 `uv run --project api pytest`；integration 默认 CI-only）：`tools`/`allowed_tools`/`disallowed_tools` 分离、`can_use_tool` 只处理需交互、接管者校验、幂等 / 过期 / 未知 request、生命周期清理、切换 × 挂起竞态串行。
- **真实浏览器 E2E**：Preview 触发审批 → allow 续跑同一 run / deny 语义；AskUserQuestion 选项作答；ExitPlanMode 计划确认；切换 mode / model 菜单；接管者定向呈现；重复提交反馈。
- **多租户与安全边界**：接管者校验不可被容器绕过（bypass + Bash 读不到判定）；Published 已知边界须知情接受并记账。用 `/tenant-boundary-review`、`/agent-runtime-security`。
- 详细验收清单见[测试验收](../08-测试验收/agent-permission-hitl.md)。

## 8. 已定决策（收敛于决策记录）

9 条决策（接入点在共享 Facade、控制命令 vs HITL 应答、统一管线 kind 分流、审批权 = 接管者、permission_mode 两处接线、切换 × 挂起串行、发起时快照判定、全终结路径清理、两个硬前置）全部已在[决策记录](../10-决策记录/agent-permission-hitl-decisions.md)拍板。本 PRD 不重复推导；技术落点见后端 / 前端 / 集成 TRD，协议细节见[接口与数据契约](../05-接口与数据契约/agent-permission-hitl-session-contract.md)。
