# Agent 权限模式与 HITL 双向通道

> 状态: 草稿 | 日期: 2026-09-01

## 关联文档

- 拆分来源: [agent-config-injection](./agent-config-injection.md)（本需求从其第一刀边界拆出）
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（决策 5、消息链路缺口、安全三条）
- 相关需求: [agent-edit-publish-frontend](./agent-edit-publish-frontend.md)、[agent-preview-session-resume](./agent-preview-session-resume.md)
- 前端审批 UI 承接: [agent-chat-assistant-ui](./agent-chat-assistant-ui.md)（其 Phase 3 前端审批卡片部分并入本需求交付；assistant-ui 提供 `respondToApproval`/`ToolApprovalOption` 能力）

---

## 一句话

打通 agent 运行时的**权限控制与人机交互反向通道**：编辑者在配置端定义"发布后终端用户可切换的 permission 模式集合"，用户在会话中按被允许的范围切换；配套 HITL 双向通道，让非 bypass 模式下的工具审批、AskUserQuestion、限流提示能真正流转到前端并收回用户答复。

## 优先级

**P0（config-injection 第一刀的最重一块，架构级）**——决策记录已将其定为第一刀必做，因体量与强绑定关系，2026-09-01 决定从 config-injection 拆出独立推进。

## 拆分背景

`agent-config-injection` 第一刀原将 permission 菜单（决策 5 / PRD I-2）与 HITL 双向通道（PRD M-3）纳入必做范围。实际实现时，config-injection 收敛为「L1/L2 结构化注入」的稳妥切片（`api/core/agent_sdk/config_injection.py:20-23` 注释明证："L1/L2 only，permission_mode/HITL 是独立大任务"），运行时仍硬编码 `bypassPermissions`。本需求承接这块被切出的架构级工作。

## 为什么 permission 与 HITL 必须同批（强绑定，实证）

- 运行时 `build_options` 一旦去掉 `bypassPermissions`、放开非 bypass 档（default/plan/acceptEdits），SDK 就会通过 `can_use_tool` 回调发起工具审批请求；**若没有 HITL 反向通道接住，会话会卡死在在途请求上**（发新消息只会起新 run，解不开挂起的 `can_use_tool`）。
- 反之，HITL 通道做好才敢放开非 bypass。
- 决策记录称此为 "HITL ↔ permission 强绑定（关键顺序依赖）"。故两者必须同一需求内交付。

## 范围

### 做

- **权限模式两层机制（决策 5 / I-2）**
  - 配置层：编辑者定义 publish 下终端用户可选的 permission 模式集合（含 bypass；preview 下编辑者可直接用任意模式）。
  - 用户层：终端用户在会话中于被允许集合内切换当前模式。
  - 需评估数据落点：配置层落 `AgentSoulConfig.sdk`（当前仅单值 `permission_mode`，需扩为"允许集合"概念）；用户当前选择落 `AgentRuntimeSession`（当前无此列，需评估是否持久化 + migration）。
- **HITL 双向通道（M-3，反向全链路）**
  - runtime：`build_options` 去 bypass、传 `can_use_tool` 回调。
  - 中性 union + SSE：新增消息类型（如 `permission_request` / `question`）+ 对应 SSE 事件。
  - Runner/Node 新端点：把用户答复路由回挂起的控制请求（如 `POST /sessions/{id}/permissions/{request_id}`）。
  - SessionActor：writer 接第三种命令（回答），解开在途 `can_use_tool`，而非只起新 run。
  - 前端：审批 UI + AskUserQuestion 问题选项 UI。
- **M-2 限流等系统消息透出**（同属消息链路，顺带做）：SystemMessage/RateLimitEvent 不再在 Layer 1 静默丢弃，被限流时前端有提示。
- **运行时会话内热切**：评估接 SDK `set_permission_mode`，支持会话内切换而非仅容器启动参数定死。

### 复用（非从零造）

- `AgentRuntimeSession` 已有 HITL 骨架：`pending_form_id` / `pending_tool_call_id`（ENG-637，`dify.ask_human`，workflow owner 已在用）。本需求评估复用此暂停/恢复机制承接权限审批，而非另造一套。

### 不做（本需求边界）

- thinking 透出（决策记录一期明确不做）。
- L1/L2 结构化配置注入（已在 config-injection 交付）。

## 退出条件

- preview 支持非 bypass 运行：触发危险工具走审批流、AskUserQuestion 可作答、被限流有提示。
- 编辑者能在配置端定义 publish 可选 permission 集合，终端用户能在允许范围内切换且持久化行为明确。
- 运行时 `build_options` 不再硬编码 bypass；权限来自配置。

## 待核实项（启动时回查）

- SDK `set_permission_mode` 的确切用法与会话内热切可行性。
- 中性 union 新消息类型 + SSE 事件 + Runner/Node 回答端点 + SessionActor 第三种命令的完整改动面。
- `AgentSoulConfig.sdk` 由单值 `permission_mode` 扩为"允许集合"的 schema 形态（JSON 列，无表迁移）。
- 用户当前选择是否需持久化到 `AgentRuntimeSession`（需 migration）还是仅活会话内存。
