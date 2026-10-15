# 换端点/凭证后运行时连不通的错误反馈

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- 拆分来源: [agent-endpoint-change-session-invalidation](./agent-endpoint-change-session-invalidation.md)（原需求的会话失效链路已修复；剩下的"连不通错误反馈"独立于此）
- 相关需求: [agent-config-injection](./agent-config-injection.md)（端点/凭证经配置注入进容器 env）、[agent-permission-hitl](./agent-permission-hitl.md)
- 相关决策: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（config 注入触发容器重建 + 凭证按租户/按 app 注入）

---

## 一句话

编辑者把模型端点（`ANTHROPIC_BASE_URL`）或凭证（`ANTHROPIC_API_KEY`）改成一个**不可达或不匹配**的值并保存后，容器按新配置重建，但发消息时新容器连不通上游——当前用户侧只看到"发消息无响应"，没有明确的错误反馈，需要给出可预期的失败提示。

## 优先级

**P1**——换错端点/凭证是配置调试中的常见误操作；静默无响应会被误判为系统故障，且难以自查。

## 背景（实证，2026-09-01；拆分澄清，2026-09-03）

原需求 [agent-endpoint-change-session-invalidation](./agent-endpoint-change-session-invalidation.md) 混合了两类问题，核对代码后区分如下：

1. **旧 session 失效**（已修复）：换端点触发容器重建，但 `/recreate` 保留宿主 bind-mount transcript 目录（`api/core/agent_sdk/node/http_surface.py` `_recreate`），重开同 session_id 时 `_resolve_create_or_resume`（`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`）探测本地 transcript 并 `resume` 续接。上下文不再断裂。→ 该链路在原需求中标记已完成。

2. **换错端点/凭证导致连不通**（本需求）：resume 能接回历史上下文，但如果新配置本身错误（端点不可达、key 不匹配、端点与 key 不配套），发消息时 SDK 客户端向上游请求会失败。这不是 session 失效，resume 无法解决。当前缺少把这类"新容器配置连不通"翻译成用户可见错误反馈的显式路径。

即：换错端点保存 → 容器重建成功 → session 也能 resume → 但发消息打不通上游 → 用户看到"无响应"。

## 范围

### 做

- **失败可见**：新容器按错误的端点/凭证运行后，发消息失败时向 Preview 前端返回明确的错误事件（而非静默 hang / 无终结的运行态），至少区分「上游端点不可达 / 认证失败」与「其他运行时错误」。
- **错误来源定位**：错误反馈需能让编辑者判断问题出在**配置**（端点/凭证）而非系统故障，引导其回到配置页修正。
- **失败态的会话状态**：发消息失败后会话不应卡在"运行中",要落到明确的失败终结态（参考 SessionActor 的 error/terminal 语义）。

### 不做（本需求边界）

- 不做配置**保存期**的端点/凭证连通性预校验（那属于 provider 配置期校验，见 [agent-publish-data-layer](./agent-publish-data-layer.md) 的 C-4；本需求只做**运行期**发消息失败的反馈）。
- 不改变"端点/凭证进 env 必须重建容器"的既有架构。
- 不做 session 失效处理（已在原需求闭环）。

## 退出条件

- 换到不可达端点或不匹配凭证并保存后，发消息**不会**出现"无响应/无终结"的无反馈状态；前端收到明确失败事件。
- 错误反馈能区分"配置类失败（端点/凭证）"与"其他运行时错误"，引导用户回配置页修正。

## 待核实项（启动时回查）

- SDK 客户端（`ClaudeSDKClient`）在上游端点不可达 / 认证失败时的具体异常/终端信号形态，以及 `SessionActor._reader_loop` 当前如何处理这类失败（是否已落 error 终结，还是 hang）。
- 运行期错误信息中是否可能泄漏租户凭证/端点细节，反馈给前端前需脱敏（多租户边界）。
- 与 provider 配置期校验（[agent-publish-data-layer](./agent-publish-data-layer.md) C-4）的边界：保存期预校验落地后，本需求的运行期反馈是否仍必要（大概率仍需，作为兜底）。
