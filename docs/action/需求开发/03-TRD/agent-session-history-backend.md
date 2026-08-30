# Agent 会话历史按回合聚合 + 工具回显 — 后端 TRD

> 状态: 已完成 | 日期: 2026-08-31

## 关联文档

- PRD: [agent-session-history](../02-PRD/agent-session-history.md)
- 决策记录: [agent-session-history-decisions](../10-决策记录/agent-session-history-decisions.md)
- 接口契约: [agent-session-history-projection](../05-接口与数据契约/agent-session-history-projection.md)
- 前端 TRD: [agent-session-history-frontend](./agent-session-history-frontend.md)
- 相关背景: [agent-preview-session-resume](../01-需求池/agent-preview-session-resume.md)

## 概述

修复 preview 历史投影的两个同源缺陷：工具记录丢失、消息拆碎。改动**集中在投影 row builder**（`_session_message_to_row`），把 SDK transcript 的 tool_use/tool_result 块解析进 `SessionMessageView.tool_events`，并按回合把碎片消息聚合为一条 assistant 消息。**不建消息表、不改实时路径**（ADR-1/ADR-3）。

## 模块结构

```
api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py
  ├─ ClaudeSdkSessionReader.get_session_messages (:321-323)  ← 编排,可能改为聚合而非逐条 map
  ├─ _session_message_to_row (:335-347)                      ← ★主改点:解析工具块
  ├─ _extract_message_text (:350-363)                        ← 复用(取最终文本)
  └─ (新增) 工具块解析 + 回合聚合 helper
api/core/agent_sdk/application/runner/message_projection.py
  └─ project_messages (:30-44)                               ← 不改(已读 tool_events/run_id)
api/core/agent_sdk/application/contracts.py
  └─ SessionMessageView (:108-124)                           ← 不改(字段已备)
```

## 核心设计

### 前提已实测坐实（2026-08-30，真实 transcript session `90a36a35...`）

原"第 0 步先核实"已完成，结论定稿（[ADR-4](../10-决策记录/agent-session-history-decisions.md) / [接口契约 §6](../05-接口与数据契约/agent-session-history-projection.md)）：

- **分组键 = `message.id`**（`SessionMessage.message` raw dict 的 `id`）——同回合 assistant 碎片共享；run_id/parent_tool_use_id 不可用。
- **transcript 每行 4 类 type**：`user`/`assistant`（保留）、`queue-operation`/`attachment`/`ai-title`（噪音，**当前投影没丢 → 空碎片真凶**）。
- **content blocks**：`text`/`thinking`/`tool_use`/`tool_result`，`tool_use.id` ↔ `tool_result.tool_use_id` 实测配对有效。
- **额外可用**：顶层 `timestamp`（修 `created_at` 恒 0）、`message.stop_reason`/`usage`。

### 聚合算法（`_session_message_to_row` 重写 → 改为 `_project_transcript`）

现有 `get_session_messages`（:321-323）逐行 map 的模式**改为整体聚合**（一次拿全部行再分组）：

```
1. 过滤：只保留 type ∈ {user, assistant}，丢弃 queue-operation/attachment/ai-title。
2. 解析每行 message.content blocks：
     text      → 该行文本
     thinking  → 丢弃（MVP，不透出）
     tool_use  → {tool_use_id=block.id, name=block.name, args=block.input}
     tool_result（user 行）→ 暂存 {tool_use_id: (content, is_error)}
3. 按 message.id 归并相邻 assistant 行为一条：content=text 拼接、tool_events=tool_use 列表。
4. 配对：用步骤 2 暂存的 tool_result 按 tool_use_id 回填每个 tool_event 的 result/is_error。
5. user 提问（content=str）单独成 user 行；tool_result 的 user 行不单独成消息（只供配对）。
6. 组装 SessionMessageView：content / tool_events / run_id=message.id / created_at=timestamp。
```

### 工具块解析（复用实时侧逻辑）

解析 `ToolUseBlock`/`ToolResultBlock` 复用实时侧现成逻辑（`_translate_assistant` :135-154 / `_translate_user` :156-171 / `_tool_result_payload` :199-203），避免两路分叉、保证与实时结构一致（[ADR-2](../10-决策记录/agent-session-history-decisions.md)）。

> **注意**：实时侧处理的是 `AssistantMessage`/`UserMessage` 对象；回读侧 `SessionMessage.message` 是 raw dict。解析目标结构相同（Anthropic content blocks），但取值方式不同（dict 取键 vs 对象取属性）——抽公共 block 解析函数时注意兼容两种输入，或各自解析后共用组装。

### 数据流（改造后）

```
transcript SessionMessage[]（raw message dict，含 tool blocks + message.id）
  → _project_transcript: 过滤噪音 + 解析 blocks + 按 message.id 分组 + 配对
  → SessionMessageView[]（content=最终文本, tool_events=配对工具项, run_id=message.id, created_at=timestamp）
  → project_messages(不变) → controller 透传 → 前端
```

## 修改清单

| 文件 | 变更 | 原因 |
|------|------|------|
| `claude_agent_sdk_runtime.py` `_session_message_to_row`（:335-347） | 扩：解析 ToolUseBlock/ToolResultBlock 填 `tool_events`（配对）；产出 `run_id` | 修工具丢失（F-1/F-3） |
| `claude_agent_sdk_runtime.py` `get_session_messages`（:321-323） | 改：从「逐条 map」改为「按回合聚合后 map」 | 修消息拆碎（F-2） |
| `claude_agent_sdk_runtime.py`（新 helper） | 新增：回合分组 + 工具块解析（复用 `_tool_result_payload` 等） | 聚合与解析逻辑 |
| `message_projection.py` / `contracts.py` | **不改** | 字段已备（`run_id`/`tool_events`） |
| `api/tests/unit_tests/core/agent_sdk/adapters/test_claude_agent_sdk_runtime.py` | 扩：工具块解析、配对、按回合聚合、空 text 不产碎片用例 | 验收 |

## 配置变更

无环境变量/配置项变更。无 DB migration（不建表，ADR-1）。

## 验证方式

- **单测**（后端从仓库根 `uv run --project api pytest ...`；integration 默认 CI-only）：
  - `_session_message_to_row` / 聚合 helper：给定含 tool_use+tool_result+text 的 transcript fixture，断言产出一条 assistant `SessionMessageView`、`tool_events` 配对正确、`content` 为最终文本、无空碎片。
  - 边界：多工具回合（Read+Bash）、失败工具（is_error）、纯文本无工具回合。
- **格式/类型**：`dev/reformat`、`dev/ty-check`（或 `dev/pyrefly-check-local api/core/agent_sdk`）。
- **真实浏览器 E2E**：发多个含工具的回合 → 刷新 → 核对历史与实时一致（配合前端）。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| ~~transcript 不带 run 归属~~ | ~~候选 A 不可行~~ | **已实测消除**：用 `message.id` 分组，Claude Code 同款（ADR-4） |
| 历史解析与实时 `_translate_*` 分叉 | 两路结构不一致,前端要写两套 | 复用实时侧解析逻辑，收敛到同结构（ADR-2）；注意 raw dict vs 对象取值差异 |
| thinking block 处理 | MVP 丢弃，未来要展示需回改 | MVP 明确丢弃；如需折叠展示另期 |
| tool_result 富内容（`toolUseResult` 结构 / list[dict] 图片） | 序列化异常/超大 | MVP `str()`/摘要降级（PRD §4.2），富内容后续迭代 |
| 大 result 撑爆响应 | 传输/渲染压力 | 加大小上限 + 截断标记（截断值 TRD 评审定） |
| 流式未完成的 transcript（最后回合无 text 终帧） | 末条 assistant 无 content | 允许 content 为空但 tool_events 非空的 assistant 消息（进行中回合） |

## 待核实项（实现前回查）

> **实现完成（2026-08-30）**：以下已全部落实并测试通过。实现落在 `_project_transcript`（新函数，取代 `_session_message_to_row`），由 `get_session_messages` 调用。7 个单测覆盖纯文本回合/单工具配对/并行多工具同 message.id/失败工具/未完成回合/thinking 丢弃。

- ~~transcript `SessionMessage` 真实字段与 run 归属~~ → **已实测**（用 `message.id` 分组，见 ADR-4/ADR-5）。
- ~~实时侧 `_translate_*` 能否直接抽出复用~~ → **不复用**：实时是 SDK 对象、回读是 raw dict，取值方式不同；历史侧独立解析 raw dict 的 content blocks，只保证产出 `tool_events` 结构与实时对齐。
- ~~`created_at`：transcript 顶层有 `timestamp`，实现时一并填~~ → **做不到，保持 0**：SDK 的 `_to_session_message` 只搬运 type/uuid/session_id/message/parent_tool_use_id 五字段，丢弃了顶层 timestamp；回读侧 `SessionMessage` 拿不到。前后端按数组顺序显示、不靠 created_at 排序，MVP 可接受。
- ~~噪音行过滤~~ → **不需要**：SDK 的 `_is_visible_message` 已滤掉 queue-operation/attachment/ai-title/isMeta/isSidechain（实测 57 行→33 条）。空碎片真凶是逐条未聚合 + tool 消息无 text 块，非投影没滤噪音（修正 ADR-4 原定性）。
- `SessionMessage.message` 稳定为 dict（实测确认；SDK 版本升级需回归）。
