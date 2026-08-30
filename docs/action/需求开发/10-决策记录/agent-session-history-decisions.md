# Agent 会话历史投影 — 决策记录（ADR）

> 状态: 已完成 | 日期: 2026-08-31

## 关联文档

- 需求来源: [agent-session-history](../01-需求池/agent-session-history.md)
- PRD: [agent-session-history](../02-PRD/agent-session-history.md)
- 接口契约: [agent-session-history-projection](../05-接口与数据契约/agent-session-history-projection.md)
- TRD: [后端](../03-TRD/agent-session-history-backend.md) / [前端](../03-TRD/agent-session-history-frontend.md)
- 相关背景: [agent-preview-session-resume](../01-需求池/agent-preview-session-resume.md)

---

## ADR-1：缺口定性为「投影未解析」，修投影而非建持久化层

**背景**：刷新后工具记录消失 + 消息被拆碎。需先判定是「工具事件没存」还是「存了没读出来」。

**决策**：定性为**投影环节缺口**，修 `_session_message_to_row`，**不新建消息表**。

**理由**（代码全链路核实 2026-08-30）：
- 后端不建自建消息表，历史完全依赖 Claude SDK transcript 文件（`contracts.py:108-124` 注释明确「never parses the private session-file format nor rebuilds bodies from a legacy Message table」）。
- transcript 里**已含**完整 tool_use/tool_result 块（等价「已入库」）；实时 SSE 路径（`claude_agent_sdk_runtime.py:135-171`）能解析出来就是证据。
- 缺口在回读路径 `_session_message_to_row`（:335-347）只映射 4 个字段、丢弃工具块。

**如何应用**：改动集中在投影 row builder + 前端映射，不碰存储、不引入新表、不改数据源。延续 [agent-preview-session-resume](../01-需求池/agent-preview-session-resume.md) 确立的「transcript 为权威数据源」方向。

**取舍**：放弃「建消息表冗余存储工具事件」的方案——那会引入双写一致性问题，且与 SDK transcript 权威源设计冲突。

---

## ADR-2：工具事件在返回结构里「配对成一项」，与实时 SSE 结构统一

**背景**：一条消息的 `tool_events` 里，tool_use 和 tool_result 可以各占一项（贴近 transcript 原始形态），也可以配对合并成一项。

**决策**：**配对成一项**（每个工具一项，含 `tool_use_id`/`name`/`args`/`result`/`is_error`）。

**理由**（用户确认 2026-08-30）：
- 与实时 SSE 侧的折叠结果一致：前端 reducer `reduceToolEvent`（`session-command-state.ts:57-80`）已经把实时的 tool_use + tool_result 配对成一个 `ToolInvocation`。历史投影配对后，前端 `projectHistory` 的映射逻辑与实时下游完全复用，两路收敛到同一 `ToolInvocation` 形态。
- 若各占一项，前端需为「历史」单独写一套配对逻辑，与实时路径分叉，维护成本高、易不一致。

**如何应用**：见[接口契约 §4](../05-接口与数据契约/agent-session-history-projection.md)。后端在 row builder 内按 `tool_use_id` 配对；前端映射直接 1:1 到 `ToolInvocation`。

---

## ADR-3：范围只修历史投影，实时 SSE 路径不动

**背景**：可以只修历史投影，也可以顺带把实时 SSE 的消息切分也改成按回合聚合。

**决策**：**只修历史投影**（后端 row builder + 前端 projectHistory）；实时 SSE 解析与 reducer 折叠**不动**。

**理由**（用户确认 2026-08-30）：
- 实时路径当前工作正常（工具卡片实时可见、按 run 折叠）。改它是扩大爆炸半径、无收益。
- 两个症状都只在**历史回读**时出现，根因单一（row builder）。最小闭环即可根治。

**如何应用**：改动文件限定在 `_session_message_to_row`（+ 必要的 transcript 解析 helper）与前端 `projectHistory`。实时 `_translate_*`、`reduceSessionState`、`ToolInvocation` 类型均不改。

**取舍**：放弃「实时+历史一并对齐」的彻底统一——收益不足以抵消回归风险；若未来实时切分也需调整，另立需求。

---

## ADR-4：回合聚合键 = `message.id`（实测定稿，非 run_id）

> 状态: 已确认 | 日期: 2026-08-30（真实 transcript 实测）

**背景**：「一回合一条消息」需要分组键。原设想用 `run_id`，但实测 `SessionMessage` 顶层无 run_id/turn_id、`parent_tool_use_id` 恒 None（SDK 文档标"Reserved for future use"）。曾担心只能退启发式切分。

**决策**：**按 Anthropic `message.id` 分组**（同 Claude Code 的做法）。走"准真分组"，不用脆弱的顺序启发式。

**理由**（真实 transcript 实测，session `90a36a35...`，57 行）：
- **`message.id` 存在且同回合共享**：同一回合的 assistant 碎片（thinking + tool_use）带**同一个 `message.id`**（如 `msg_011CeYCAZ9Kf`），与 SDK 文档 `AssistantMessage.message_id` "Multiple messages from one turn share the same ID"（[python.md:1601](../../API文档/python.md)）一致。它藏在 `SessionMessage.message`（raw dict）的 `id` 字段里——回读侧确实透传。
- **Claude Code 同款机制**：调研确认 Claude Code 读自己的 JSONL 时正是靠 `message.id` 把流式碎片分组渲染（"one line ≠ one message"的著名坑）。我们复用同一策略。
- **配对键实测有效**：tool_use `id`（`toolu_01RRWgLN...`）↔ tool_result `tool_use_id` 实测一致，都在 content block 内。

**如何应用**：
- 后端 `_session_message_to_row` 改为：①解析 `message.content` blocks（text/thinking/tool_use/tool_result）②按 `message.id` 分组 assistant 碎片 ③按 `tool_use_id` 配对 tool_result。详见[后端 TRD](../03-TRD/agent-session-history-backend.md)。**注意（实现实测修正）**：噪音行不需投影层过滤——后端走 SDK 的 `get_session_messages`，其 `_is_visible_message` 已滤掉 `queue-operation`/`attachment`/`ai-title`/isMeta/isSidechain（实测原始 57 行 JSONL → SDK 返回 33 条，只剩 user/assistant）。**空碎片真凶是逐条 map 未聚合 + tool_use/tool_result 消息无 text 块 → `_extract_message_text` 返回空**，不是"投影没滤噪音行"（那是直接读 JSONL 时的观察）。
- 前端映射只依赖 `tool_events` 结构，不依赖分组内部，故前端可独立落地。

**后果**：
- 消除了原"赌 run_id / 可能退启发式"的不确定性——分组键确定、Claude Code 验证过。
- **不需要建索引表**（ADR-1 保持）：transcript 自带 `message.id` 足够分组。
- 额外收益:transcript 顶层带 `timestamp`（**但 SDK 的 `_to_session_message` 只搬运 5 字段、丢弃了顶层 timestamp——回读侧 `SessionMessage` 拿不到，故 `created_at` MVP 仍保持 0**；如需真实时间戳须另辟读 transcript 的路径）、message 带 `stop_reason`/`usage`（同样在 raw message dict 内可用）。
- 残余风险：thinking block 的处理（丢弃 vs 折叠展示）需在 TRD 定；富 tool_result（`toolUseResult` 结构）MVP 降级为文本。

## ADR-5：回合粒度 = 单次 API 响应（`message.id`），非逻辑回合（实测实现后补记）

> 状态: 已确认 | 日期: 2026-08-30（实现阶段真实 transcript 复核）

**背景**：需求目标模型写"一个回合 = 一条 message，内含多个 tool_use"。实现前复核真实 transcript（session `90a36a35...`）时发现："一次用户提问 → Agent 干活 → 答复"这一**逻辑回合**内部有**多个不同的 `message.id`**（每次"LLM→工具→再 LLM"往返产生一个新 message.id）。例如"写 txt 文件"回合内有 6 个 message.id（4 次 Bash + 1 次 Write + 1 次答复），若按 message.id 分组会拆成 6 条 assistant 消息，而非 1 条。

**决策**：**按 `message.id`（单次 API 响应）粒度聚合**，即 Claude Code 同款粒度；不做"逻辑回合"级的启发式合并。用户 2026-08-30 拍板选此粒度。

**理由**：
- **命中并行多工具的原意**：`message.id` 把**同一次 API 响应**的碎片聚合——包括并行调用的多个 tool_use。实测 `msg_011CeYttju4` 一条含 `[Read, Bash]` 两个并行 tool_use，正确聚成一条，满足"一个 message 里两个 tool_use"的原始诉求。
- **顺序调用天然分条**：前一个工具结果喂给后一个决策时，是**不同** API 响应、不同 message.id，分成多条 assistant 消息——这与 Claude Code 读自己 transcript 的渲染一致，可读、可信、无脆弱启发式。
- 目标模型描述的"一条 message 多个 tool_use"在**并行**场景成立；**顺序**场景分条是正确且符合 Claude Code 约定的行为，非缺陷。

**后果**：`SessionMessageView.run_id` = `message.id`；同一 API 响应的非相邻碎片（两个 tool_use 之间夹着 tool_result 的 user 消息）也按 message.id 归并（用 message.id→累积对象的 dict，非"合并相邻"）。
