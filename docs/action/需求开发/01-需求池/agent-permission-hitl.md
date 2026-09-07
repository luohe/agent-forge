# Agent 权限模式与 HITL 双向通道

> 状态: 草稿 | 日期: 2026-09-01 | 事实校准: 2026-09-07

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

- SDK 锁定为 `claude-agent-sdk==0.2.152`（bundled Claude Code runtime 2.1.259）。自 0.2.140 起，`ClaudeSDKClient` 的 string prompt 路径可与 `can_use_tool` 共用控制通道，因此“不支持 string prompt”已不再是 HITL 前置阻塞；但 AgentForge 尚未实现产品 HITL，仍须针对**本地已安装 wheel**做最小 Probe，确认 permission result、AskUserQuestion / ExitPlanMode、会话内切换及 callback shadowing 的精确行为。文档或其他版本实现不能替代 Probe。
- 当前 runtime 将最终工具集合同时写给 `ClaudeAgentOptions.tools` 与 `allowed_tools`，并固定 `permission_mode="bypassPermissions"`，未传 `can_use_tool`。
- SDK 语义必须分开：
  - `tools`：模型可见、可尝试调用的工具集合；
  - `allowed_tools`：其中无需交互、自动批准的子集；
  - `disallowed_tools`：明确禁止的工具；
  - `can_use_tool`：仅当权限判定仍需要交互时回调，不是每次工具调用的观察器。
- 因当前 `tools == allowed_tools` 且 bypass，现有链路没有真实审批点。实现 HITL 时不能继续把同一集合同时塞进两者。
- `AskUserQuestion` 与 `ExitPlanMode` 当前在工具策略中被标为 disabled，并由 runtime 展开阶段过滤，实际上不会进入 SDK 启动工具集合；不能把它们描述为“已作为普通 tool_use 流到前端”。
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
- preview 能触发真实审批并在批准/拒绝后继续同一 run；AskUserQuestion / ExitPlanMode 解除当前过滤后能展示、作答并继续。
- system / rate-limit notice 的已有后端部分实现被复用，前端提示和端到端测试闭环。
- 旧 Workflow 字段未成为新实现依赖。

## 待决策

- permission 可选集合与会话当前值的 schema、默认值、持久化位置和租户边界。
- 平台强制 `disallowed_tools` 与编辑者工具选择的合并优先级。
- 审批超时、断连、重连、重复回答、并发请求和 session 恢复语义。
- `set_permission_mode` 在 0.2.152 本地 wheel 中是否可用于活会话热切，以及其与挂起审批的竞态行为。
