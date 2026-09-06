> 状态: 新建 | 严重度: 中 | 日期: 2026-09-05

# Preview 会话把 SDK 后台任务生命周期事件（task_started/progress/notification）错误地渲染到系统通知横幅，且终态无法回填到工具卡片、刷新后彻底丢失

同源的两段缺陷合并记录（内部编号 A / B）：都源于 SDK 的「后台任务」（`run_in_background` 的 Bash / Monitor / 后台子 agent）生命周期事件在 preview 会话里没有正确的落点。A 段是实时呈现放错位置，B 段是刷新后终态取不回。

> **背景澄清（避免与相邻概念混淆）**：SDK 里有三个都叫 "task" 的不同概念，本缺陷只涉及第 ① 个：
> - ① **后台任务生命周期**：`task_started` / `task_progress` / `task_notification`（`SystemMessage` 子类，走 `event=system` 通道）——本缺陷。
> - ② **待办清单/规划**：`TaskCreate` / `TaskUpdate` / `TaskGet` / `TaskList`（工具调用，走 `tool_use`）——见 [agent-preview-todo-plan-surface](./agent-preview-todo-plan-surface.md)。
> - ③ **普通子 agent**：`Agent` 工具（`tool_use`/`tool_result`）——当前工具卡片已能正确 running→done，无缺陷。

## 关联

- 发现于需求: [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md)（会话对话前端）、[agent-config-injection](../01-需求池/agent-config-injection.md)（预览能力最终同步到生成）
- 同源相邻缺陷: [agent-preview-session-event-stream](./agent-preview-session-event-stream.md)（SSE 事件流建模；system 通道全量透传即在该次重构中引入）
- 待办清单缺陷（概念 ②，独立）: [agent-preview-todo-plan-surface](./agent-preview-todo-plan-surface.md)
- 接口契约: [session-contract §3.4](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)（SSE 事件、system 通知）
- 代码位置:
  - 后端 system 翻译（漏提 tool_use_id、未处理 TaskUpdatedMessage）: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:252-285`（`_translate_system`）
  - 中性通知载体（无 tool_use_id 字段）: `api/core/agent_sdk/application/runner/sdk_runtime_port.py:75-90`（`SdkSystemNotice`）
  - SSE system 帧: `api/core/agent_sdk/application/runner/sse_events.py:176-200`（`system_notice`）
  - actor 投影: `api/core/agent_sdk/application/runner/session_actor.py:262-277`（`_project` 的 SdkSystemNotice 分支）
  - 历史投影（只认 tool_use/tool_result，不认 task-notification）: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:557-630`（`_project_transcript`）
  - 前端横幅过滤（只挡 init/hook.*）: `web/features/agent-v2/agent-detail/configure/components/preview/agent-preview-session-chat.tsx:240-247,291-303`
  - 前端 system 收集: `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts:185-190`
  - 前端 SSE 解析: `web/features/agent-v2/agent-detail/configure/components/preview/session-stream-adapter.ts:53-56,137-141`

## 现象

### A 段：后台任务生命周期事件错误地堆在系统通知横幅上，且永不消失

聊天标题栏下方的 `.shrink-0` 系统通知横幅（`agent-preview-session-chat.tsx:291-303`）会显示 `Task Started` / `Task Progress` / `Task Notification` 这类干标签：

- 横幅是 **append-only、按 `type` 只留最新一条、且从不清除**（除非新建/重启会话，见 `use-agent-session.ts:186,319`）。因此 `task_started` 一到，"Task Started" chip 就永久挂着不动，`task_progress` 永远写着 "Task Progress"——**把「发生过一次的事件」当成「当前状态」显示了**，用户因此感觉「任务永远停在那儿，不会结束」。
- `describeSystemNotice` 只能挤出干标签（它找 `summary`/`message`，而 task 消息给的字段名不同），对用户无信息量。
- 语义错位：`task_*` 本质是「某个工具调用（后台 Bash / Monitor / 后台子 agent）派生的后台活动」的状态，天然归宿是**对应那张工具卡片**，而非会话级横幅。

### B 段：后台任务终态刷新后退回中间态

- 后台任务启动瞬间，其 `tool_result` 存的是 `async_launched`（"已丢到后台"中间态，**不是**结果）。工具卡片此刻看起来像 done。
- 任务真正完成时，SDK 发 `task_notification`（`status ∈ completed|failed|stopped`）。实时聊天时这条能到（若做了 A 段则可回填卡片）。
- **但用户一刷新页面**：前端内存清空，从后端拉历史重建对话，而 `task_notification` 在后端历史投影这层取不到 → 卡片退回 `async_launched` 中间态，看不到它其实早已完成/失败。

## 根因（定位）

### A 段（已确认）

`_translate_system`（`claude_agent_sdk_runtime.py:252-285`）用通用 `SystemMessage` 分支吞掉了全部 task 消息：只搬 `subtype` + `data` + `parent_tool_use_id`，**没有提取 `tool_use_id`**（它是消息对象上与 `data` 平级的独立字段，不在 `message.data` 里）。因此这条能把终态关联回卡片的 id 从后端第一站就漏了，一路（`SdkSystemNotice` → `system_notice` → SSE → 前端 adapter）都没有它。前端遂只能把 `task_*` 当无法归属的会话级通知，落进横幅；横幅过滤器（`agent-preview-session-chat.tsx:240-247`）又只排除 `init` 和 `hook.*`，`task_*` 全部漏过。

**额外缺口（已确认，实现 A 段必须一并处理）**：
1. **`TaskUpdatedMessage` 完全未处理**。被 `TaskStop` 杀掉的任务，其终态**只以 `TaskUpdatedMessage(status=killed)` 到达，不发 `TaskNotificationMessage`**（SDK `types.py:1223-1249`）。`_translate_system` 没有该分支，连实时都收不到。终态应覆盖 `TERMINAL_TASK_STATUSES = {completed, failed, stopped, killed}`。
2. **短命后台任务未必发全套进度事件**。实测（2026-09-05，见下）一个 15 秒后台 Bash 只观察到启动 tool_result + 终态 task-notification，未见独立 `task_started`/`task_progress`。故实现不能假设 `task_started` 一定先于 notification 到达。

### B 段（已确认，SDK 架构级死结）

后端历史读取走 SDK 的 `get_session_messages`（`claude_agent_sdk_runtime.py:522`）→ `_project_transcript`（`:557-630`，只配对 `tool_use`/`tool_result`）。而 task 终态在 transcript 里的落地形态是 **`type: "queue-operation"`**（及 `attachment.queued_command`），内容为 `<task-notification>...<tool-use-id>...<status>...</task-notification>` 的 XML。经 SDK 源码逐行确认：

- SDK 解析器 `_parse_transcript_entries`（`_internal/sessions.py:826,897`）的 `_TRANSCRIPT_ENTRY_TYPES = frozenset({"user","assistant","progress","system","attachment"})` **不含 `queue-operation`**——该条在**解析阶段就被丢弃**。
- 即便是 `attachment` 形态，`get_session_messages` → `_entries_to_session_messages` 的 `_is_visible_message`（`:1023-1036`）也只放行 `type in {user, assistant}`，仍会滤掉。
- 核对 `sessions.py` 全部 40+ 函数：**SDK 未提供任何不被过滤的公开读取接口，也没有「读历史 task 状态」的 API**。

因此刷新后要拿到后台终态，唯二途径都直接耦合 transcript 磁盘格式、SDK 升级易断：调 SDK 私有函数 `_parse_transcript_entries`，或自读原始 `.jsonl` 并解析 XML。这与现有「历史只经 `get_session_messages` 读」的架构相悖。

### 实测佐证（2026-09-05）

在本机 Claude transcript 上起真实后台任务 `b6cvghq7r`（15s），抓到：
- 启动：`type:user / tool_result`（tool_use_id `toolu_bdrk_01Hpx...TYdy`），content = `"Command running in background... You will be notified when it completes"`（即 async_launched 中间态）。
- 完成：`type:"queue-operation"` / `<task-notification>`，`<tool-use-id>` 与启动同 id，`<status>completed</status>`。
→ 同时印证 A 段可行（tool_use_id 能精确回指卡片）与 B 段死结（终态类型 `queue-operation` 连 SDK 解析都进不来）。

## 影响面

- 爆炸半径：单 agent 预览会话的 UI 呈现层；**不涉及安全、多租户边界、数据正确性**。
- A 段：体验缺陷 + 语义误导——横幅噪音让用户误以为任务卡死；后台任务实时终态不落到卡片。
- B 段：刷新后后台任务卡片停在中间态（信息缺失，非错误结果）。在「配置预览」场景下 `run_in_background` 后台任务本身低频，B 段是低频中的更窄情形。

## 处置

先记录，暂不改代码。方案分两段，可独立实施：

### A 段（推荐做，实时对齐官方；成本中、风险低）

- 呈现深度定为「只保持 running」（不实时显示 token/进度数字）——`task_progress` 高频事件仅维持卡片 running，避免每帧重渲染（利用 assistant-ui 按源对象引用缓存的特性）。
- 后端：`_translate_system` 在通用 `SystemMessage` 分支**之前**增加 `TaskNotificationMessage` / `TaskUpdatedMessage`（及可选 `TaskStartedMessage`）分支，提取 `tool_use_id` + `status`；`SdkSystemNotice` 增 `tool_use_id` 字段；`system_notice` / actor 投影 / SSE payload 带上它（共 4 处）。
- 前端：adapter 解出 `taskToolUseId` + `status`；reducer 按 `tool_use_id` 回填对应 `toolInvocation` 终态（覆盖 `{completed, failed, stopped, killed}`）；横幅过滤器排除全部 `task_*`。

### B 段（建议暂缓；刷新一致性收益 vs. 脆弱耦合不对等）

- 唯一可行路径：后端历史投影绕过 `get_session_messages`，自读原始 `.jsonl`（或调 SDK 私有 `_parse_transcript_entries`），辨认 `queue-operation`/`queued_command` 里的 `<task-notification>`，按 `tool_use_id` 合并终态进 `_project_transcript` 的对应 tool_event。
- 风险：耦合 transcript 磁盘格式，SDK 升级易断，违背现有架构约束。
- 若不做：刷新后卡片停在 `async_launched`/done 中间态，属「少信息」而非「错误」，可接受。
