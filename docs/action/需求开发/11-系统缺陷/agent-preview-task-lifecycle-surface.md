> 状态: 已完成 | 严重度: 中 | 日期: 2026-09-06

# Preview 后台任务通知与 Assistant 消息边界错误

## 关联文档

- 需求来源: [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md)
- 相邻缺陷: [agent-preview-session-event-stream](./agent-preview-session-event-stream.md)
- 待办清单展示（独立问题）: [agent-preview-todo-plan-surface](./agent-preview-todo-plan-surface.md)
- 接口契约: [claude-agent-sdk-client-migration-session-contract](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)

## 概念边界

本缺陷只处理 Claude SDK 的后台任务生命周期：`task_started`、`task_progress`、`task_updated`、`task_notification` 和 `background_tasks_changed`。

它不处理：

- `TaskCreate`、`TaskUpdate`、`TaskGet`、`TaskList` 规划工具的清单展示；
- 普通前台 Bash 的成功/失败卡片；
- 将后台进程的最终状态回填到启动它的 Bash 卡片。

产品语义与 Claude 官方界面一致：

- Bash 工具卡表示“后台任务启动调用”的结果；成功返回任务 ID 后保持绿色；
- 后台任务最终成功或失败由通知触发的独立 Assistant continuation 表达；
- 两个生命周期不合并。

## 已确认现象

### 实时重复 Bash 卡

一个后台 Bash 实际只产生一次 `tool_use` 和一次 `tool_result`，但任务完成通知触发新的 Assistant 回复后，实时界面会再次显示原 Bash 卡。

真实事件序列证明：

1. 用户 run 内先后产生多个 Assistant `message_id`，其中一个包含 Bash；
2. run 的 `message_end` 到达后，旧 `answer` 与 `toolInvocations` 仍留在前端 run state；
3. 后台任务终态随后触发一个没有 `message_accepted`、`run_id=null` 的独立 Assistant continuation；
4. 前端错误地用 `null === currentRunId(null)` 将其追加到旧消息；
5. 后续 `message_end.run_id=""` 又无条件提交旧状态，导致 Bash 卡重复。

### 实时系统横幅泄漏

后台任务事件被直接展示成 `Task Started`、`Task Updated`、`Task Notification` 等 SDK 内部标签，既重复最终 Assistant 回复，也把事件日志误当成用户状态。

### 刷新后原始 XML 泄漏

SDK 将后台终态以 synthetic user message 注入历史：

```xml
<task-notification>
  <task-id>...</task-id>
  <tool-use-id>...</tool-use-id>
  <status>failed</status>
  <summary>...</summary>
</task-notification>
```

历史投影原先把所有字符串 user message 当作真人输入，导致刷新后直接显示 XML。

### 自治 Result 与用户 run 的并发风险

实时 SDK 的 `ResultMessage.origin.kind` 可标识 `task-notification`。若忽略 origin，后台通知的自治 Result 会被错误归给 pending FIFO 的首个用户 run，从而提前结束并弹出正在执行的用户 run。

## 根因

前端混淆了四类身份：

- `run_id`：平台执行生命周期、FIFO、停止和 sequence 去重；
- `message_id`：Assistant 消息边界；
- `tool_use_id`：工具调用身份；
- `task_id`：后台任务身份。

原实现用单一 `answer/toolInvocations/currentRunId` 表示整个 run，并假定一个 run 只有一条 Assistant 消息。该假设不成立：一个 run 可包含多个 `message_id`，后台通知 continuation 还可能完全没有 `run_id`。

历史侧的公开 `get_session_messages()` 会丢失原 transcript 的 `origin`，因此无法以身份级标记绝对区分 synthetic 通知和完全同形的用户手写 XML。

## 已实施修复

### 前端消息投影

- 使用 `message_id` 聚合 Assistant draft；`run_id` 仅管理执行状态。
- 无 run 的后台 continuation 创建独立 Assistant 消息，不继承上一条消息的文本或工具调用。
- `message_end` 只结束其对应消息，不再无条件重复提交旧状态。
- 同一 run 内多个 Assistant message 保持事件顺序。
- 用户在首个 Assistant fragment 到达前继续发送时，仍保持“用户 1 → 回复 1 → 用户 2”的会话顺序。
- `tool_use` 按 `tool_use_id` 幂等 upsert；不同 ID 的相同命令仍视为不同调用。
- 空字符串或纯空白 `run_id` 在 SSE adapter 中归一化为 `null`。

### 后端实时协议

- 无 pending run 的 `message_end` / `agent_stopped` 使用 JSON `null`，不再发送空字符串占位。
- `ResultMessage.origin.kind` 进入中性 `SdkResult`。
- `task-notification` 等自治 Result 使用 `run_id=null`，且不消费、不中断 pending human run FIFO。

### 通知展示

以下后台内部事件不再进入用户可见 system notice 横幅：

- `background_tasks_changed`
- `task_started`
- `task_progress`
- `task_updated`
- `task_notification`

其他面向用户的系统事件仍保留。后台任务最终状态继续由 Claude 的独立 Assistant 回复表达，不回填 Bash 卡片。

### 历史投影

对公开历史中的 synthetic `<task-notification>` 采用严格 best-effort 识别：

- 必须是完整单一根 envelope；
- 必须包含非空 `task-id` 和 `tool-use-id`；
- status 必须属于 `completed / failed / stopped / killed`；
- `tool-use-id` 必须匹配同一历史中的真实工具调用。

匹配后只隐藏 synthetic user row，保留其后的 Assistant 最终回复；不修改 Bash 卡终态。解析失败、带外围文本、非法状态或未知工具 ID 的内容均保留。

限制：SDK 公开 `SessionMessage` 不携带 `origin`，因此与 synthetic 通知完全同形、且引用真实工具 ID 的用户手写 XML 无法绝对区分。当前实现选择满足 Preview 产品展示的严格启发式；未来应优先等待 SDK 历史 API 暴露 provenance，或建立应用侧持久化消息来源账本。

## 验证

2026-09-06 已完成：

- Agent Preview 前端测试：16 个测试文件，205 项通过；
- Agent SDK 聚焦后端测试：67 项通过；
- `git diff --check`：通过；
- 涵盖后台 continuation 独立消息、重复工具事件幂等、FIFO 多 run、Stop、任务横幅过滤、nullable run_id、自治 Result 不消费用户 run、历史 XML 严格过滤及安全降级；
- 浏览器实时失败场景验证通过：单次 Bash 仅显示一张工具卡，启动说明与最终失败回复按三个独立 `message_id` 正确排列，原始 `task_*` 横幅未显示，最终 continuation 未继承 Bash 卡。

## 验收结果

- 实时后台 Bash 仅显示一张工具卡；
- Bash 卡绿色仅表示后台任务成功启动；
- 后台成功/失败通过独立 Assistant continuation 表达；
- 顶部不再显示原始 Task 生命周期事件；
- 刷新后不再显示可识别的 synthetic `<task-notification>` XML；
- 普通前台 Bash 的成功绿色、失败红色行为保持不变。
