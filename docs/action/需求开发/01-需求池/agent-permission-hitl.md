# Agent 权限模式与 HITL 双向通道

> 状态: 已完成 | 日期: 2026-10-14 | 口径: 第一阶段已验收 | 事实校准: 2026-10-15

## 关联文档

- 拆分来源: [agent-config-injection](./agent-config-injection.md)（独立需求，不计入配置注入第一刀）
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（决策 5、消息链路缺口、安全三条）
- 相关需求: [agent-edit-publish-frontend](./agent-edit-publish-frontend.md)、[agent-preview-session-resume](./agent-preview-session-resume.md)
- 前端审批 UI 承接: [agent-chat-assistant-ui](./agent-chat-assistant-ui.md)（assistant-ui 提供 `respondToApproval` / `ToolApprovalOption` 能力）

---

## 一句话

打通 Agent 运行时的权限控制与人机交互反向通道：编辑者定义发布态可用的 permission 模式集合，终端用户在允许范围内选择；当 SDK 真正需要交互时，将工具审批、AskUserQuestion / ExitPlanMode 等控制请求送到前端并把答复交还同一在途 run。

## 优先级

**P0（独立架构级需求）**——与 permission 强绑定，但明确不属于已完成的 Config Injection 第一刀，也不得反向改写其完成口径。

## 当前态（代码核实口径）

- SDK 锁定为 `claude-agent-sdk==0.2.152`（bundled Claude Code runtime 2.1.259）。自 0.2.140 起，`ClaudeSDKClient` 的 string prompt 路径可与 `can_use_tool` 共用控制通道，因此“不支持 string prompt”已不再是 HITL 前置阻塞；但真实同 run 恢复仍须针对**本地已安装 wheel**做最小 Probe，确认 permission result、AskUserQuestion / ExitPlanMode、会话内切换及 callback shadowing 的精确行为。文档或其他版本实现不能替代 Probe。
- 当前 runtime 已拆分 `tools` 与 `allowed_tools` 并接入 `can_use_tool`；`AskUserQuestion`、`EnterPlanMode`、其隐藏依赖 `ExitPlanMode` 已进入工具策略。`EnterPlanMode` 静默进入，`ExitPlanMode` 通过 HITL 审批退出。
- SessionActor 已从 Claude Code `system/status.permissionMode`（以及 init 的 `current_permission_mode`）同步内部模式变化，并广播 `runtime_state`；ExitPlanMode 批准可选择恢复 `acceptEdits` 或 `default`。
- SDK 语义必须分开：
  - `tools`：模型可见、可尝试调用的工具集合；
  - `allowed_tools`：其中无需交互、自动批准的子集；
  - `disallowed_tools`：明确禁止的工具；
  - `can_use_tool`：仅当权限判定仍需要交互时回调，不是每次工具调用的观察器。
- 未配置 `sdk.auto_approved_tools` 时，危险工具不进入 SDK 自动批准子集，会按 permission mode 进入 `can_use_tool`；只读工具与平台 always-on 工具保留静默批准。编辑器可以显式改这个子集，包括把危险工具勾成自动批准，或把自动批准清成空列表。
- 新会话的启动模式存在 `AgentSoulSdkConfig.permission_mode`，类型是 `LaunchPermissionMode`，默认 `"default"`。集合包含 `dontAsk`，供无人值守 Agent 拒绝未预先批准的操作。容器在该字段缺失时仍回退到 `bypassPermissions`。
- 会话进行中的切换菜单是 `SessionPermissionMode`：`default`、`acceptEdits`、`plan`、`auto`、`bypassPermissions`。不提供 `dontAsk`。已经以 `dontAsk` 启动的会话会显示这个模式，用户可以切走，但不能在会话中再切回去。
- `AskUserQuestion` 与计划模式工具已解除过滤：白名单仅展示 `EnterPlanMode`（“计划模式”），运行时按依赖注入隐藏的 `ExitPlanMode`；不兼容旧的仅保存 `ExitPlanMode` 配置。
- System / rate-limit notice 的后端中性消息、SSE 映射已有**部分实现**；仍需核对前端消费、提示体验和端到端覆盖，不能继续写成“Layer 1 全部静默丢弃”，也不能宣称全链路已完成。
- 旧 Workflow 的 `pending_form_id` / `pending_tool_call_id` 属已删除链路的遗留建模，只能参考“暂停/恢复”概念，不能作为可复用的当前生产骨架或实现依赖。

## 为什么 permission 与 HITL 必须同批

- 一旦从 bypass 切到会要求用户决定的模式，且目标工具既未自动批准也未禁止，SDK 才会调用 `can_use_tool` 并等待结果。
- 若没有反向通道接住该回调，同一 run 会挂起；发送新聊天消息只会形成新命令，不能回答原控制请求。
- 因此必须先完成并验证 HITL，再开放需要交互的 permission 配置；自动批准集合与模型可见集合也必须在同一批次拆开建模。

## 目标态

### 权限与工具策略

- 配置层：编辑者定义 published 终端用户可选的 permission 模式集合；preview 编辑者可在受控范围内选择当前测试模式。
- 会话层：终端用户当前选择的模式是否持久化、持久化到哪里，需在本需求设计中明确。
- 工具策略层：分别生成 `tools`、`allowed_tools`、`disallowed_tools`，并明确平台强制项、编辑者可配置项和默认值。
- 工具分类与 UI 名单不在本文复制固定列表；以 [`web/features/agent-v2/agent-composer/builtin-tools.ts`](../../../../web/features/agent-v2/agent-composer/builtin-tools.ts) 的 visible / hidden / disabled / dependency 分类及后端对应策略为核对入口。

### HITL 反向全链路

- runtime：注入 `can_use_tool`，将需要交互的 SDK 回调转换为中性控制请求，并等待对应答复。
- 中性 union + SSE：新增稳定的控制请求事件，携带 `request_id`、工具名、输入及必要上下文。
- Runner / Node / Console：提供回答端点，把答复路由到原 session、原 request、原在途 run。
- SessionActor：持有 pending request/future；回答命令不受普通 send-message 的 run 门控阻塞；断连、停止、超时均能清理。
- 前端：审批卡片、AskUserQuestion / ExitPlanMode 专用交互、重复提交与过期请求反馈。
- notice：在已有后端部分实现上补齐前端消费与 E2E，不重复建设另一套系统消息协议。

## 不做

- L1/L2 结构化配置注入（已由 Config Injection 第一刀完成）。
- Publish 数据层与 role-aware 配置解析（归 [agent-publish-data-layer](./agent-publish-data-layer.md)）。
- thinking 透出。
- 复活旧 Workflow pending 字段或旧 Worker 链。

## 退出条件

- 0.2.140 起 string prompt + `can_use_tool` 的 SDK 前置已满足；本地 0.2.152 wheel Probe 结果仍须落入实现测试依据，关键权限行为不靠猜测。
- runtime 不再固定 bypass；`tools`、`allowed_tools`、`disallowed_tools` 按各自语义生成，`can_use_tool` 仅处理需交互请求。
- preview 能触发真实审批并在批准/拒绝后继续同一 run；AskUserQuestion / ExitPlanMode 能展示、作答并继续。进入计划模式不产生普通审批；退出计划模式展示两种批准方式、继续规划和反馈输入。
- system / rate-limit notice 的已有后端部分实现被复用，前端提示和端到端测试闭环。
- 旧 Workflow 字段未成为新实现依赖。

## 待决策

- 启动默认模式已落在 `sdk.permission_mode`，会话中可切换的集合已落在 `SessionPermissionMode`。租户级默认、以及 published 终端用户还能在哪些模式里选，仍未单独立项。
- 平台强制 `disallowed_tools` 与编辑者工具选择的合并优先级。
- 审批超时、断连、重连、重复回答、并发请求和 session 恢复语义。
- `set_permission_mode` 在 0.2.152 本地 wheel 中是否可用于活会话热切，以及其与挂起审批的竞态行为。
