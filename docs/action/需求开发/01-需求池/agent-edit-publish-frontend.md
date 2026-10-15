# Agent edit / publish 前端界面（第二期可用性子需求）

> 状态: 已完成 | 优先级: 中（第二期可用性） | 日期: 2026-10-14 | 口径: 文件编辑、对话展示、权限选择、暂停/发送、上传文件、切换 session、新建 session 已关闭。斜杠命令拆到 [agent-slash-commands](./agent-slash-commands.md)

## 关联文档（新 session 先读这两份）

- **配置注入决策记录**（后端已定的地基，前端全部挂在它上面）: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- 配置注入需求池: [agent-config-injection](./agent-config-injection.md)
- 总体规划（第二期先聊可用性）: [roadmap](../00-总体规划/roadmap.md)
- 相关需求: [agent-preview-session-resume](./agent-preview-session-resume.md)
- **前端实现选型（assistant-ui 接入评估 + 8项支持度 + 路线图）**: [agent-chat-assistant-ui](./agent-chat-assistant-ui.md)

---

## 这个 session 要干什么

讨论 **edit / publish 两态下前端界面需要哪些能力、每项怎么做**，逐项确认，产出前端侧决策（PRD / 决策记录）。**是需求讨论，不是写代码。** 沿用既定工作模式：一项一项讨论、一项一项确认。

**先决工作（新 session 第一步）**：审计前端现状——preview 前端已经有一部分（`session-transport.ts` / `session-command-state.ts` / `use-agent-session.ts` / `session-stream-adapter.ts` 都存在），**不能把已有的当新需求**。下方每项标了「关联/线索」，但**前端有没有、做没做，需新 session 自己查实**（本文标注的"现状"仅是之前配置注入讨论顺带查到的，未系统审计）。

前端代码位置线索：`web/features/agent-v2/`（agent-detail / configure / preview）、`web/app/components/base/chat/`。审计工具建议 Explore agent（快，只读）。

---

## 用户给的 8 项能力清单（正题，原文）

- [ ] 文件编辑
- [ ] 对话展示（怎么动态更新）
- [ ] 斜杠工具（slash command）
- [ ] 权限选择
- [ ] 暂停 / 发送对话
- [ ] 上传文件
- [ ] session 选择切换
- [ ] 新建 session

---

## 每项 → 关联后端决策 + 已知线索（逐项讨论用）

> 「后端」列指已在配置注入决策里定过的接线；「前端现状」是**待新 session 查实**的猜测线索，勿当事实。

### 1. 文件编辑
- **后端**：路线二（文件驱动）——编辑者直接改容器 `.claude/`（技能/CLAUDE.md/.mcp.json）+ workspace 附件；运行时零注入，SDK `setting_sources` 本就读。底层文件接口已通：`GET/POST/DELETE /nodes/apps/{app_id}/files` + `LocalFileStore`。对应决策 11/14/17。
- **前端现状**：缺文件编辑器 UI（决策文档已记为待办）。这是 edit 态的核心新界面。
- **两态差异**：edit 可改；publish 冻结（一期路径甲不隔离 L3，共用容器，L3 上线才做只读挂载 + 两实例）。

### 2. 对话展示（动态更新）
- **后端**：消息链路 = 两次转换（容器内）+ 三跳字节透传，线上 5 事件 `message_accepted / message / agent_thought / message_end / error`（`session_actor.py:176` + `sse_events.py`）。
- **前端现状（查实过）**：`agent_thought`（工具调用）**已在线上、前端解析进 `raw`，但 reducer/hook 故意丢弃不渲染**（`session-command-state.ts:68` 只推进 sequence）→ agent 调 Bash/Read 时前端空白像卡住。
- **一期要做**：① 工具调用实时渲染（低，纯前端接线，数据已在线上）② 限流等系统消息提示（低，需 Layer1 补翻译）。thinking 透出一期不做。

### 3. 斜杠工具（slash command）
- **后端**：Claude Code 原生 slash command 机制；容器内 `.claude/commands/` 走路线二文件即可被 SDK 发现。**注入链路未在配置注入决策里单独讨论过** → 新 session 需确认：斜杠命令怎么从前端触发、是走普通消息文本 `/xxx` 透传还是需要专门 UI 面板。
- **前端现状**：待查（chat 输入组件有没有 slash 面板）。

### 4. 权限选择
- **后端（重，已定）**：= permission 菜单机制（决策 5）+ **HITL 双向通道**（配置注入第一刀最重一块，架构级）。现链路整条单向，SDK `can_use_tool`/interrupt/set_permission_mode 未接。`build_options:93` 硬编码 `bypassPermissions`。**用户已确认 HITL 纳入第一刀**：preview 第一刀就支持非 bypass 运行，危险工具走审批。
- **两类交互消息**：① 权限审批（去 bypass + 传 can_use_tool 回调才有）② AskUserQuestion/ExitPlanMode（不是独立 SDK 类型，就是普通 ToolUseBlock，当前当 agent_thought 流过前端又不渲染）。
- **前端要做**：permission 菜单（编辑者定义 publish 可选档）+ 审批 UI + AskUserQuestion 问题选项 UI。依赖后端反向通道（新 SSE 事件 + Runner/Node 回答端点 + SessionActor 第三种命令）先通。

### 5. 暂停 / 发送对话
- **后端（已通）**：发送 = `POST` message（`preview_sessions.py` PreviewSessionMessagesApi.post，转发 {message_id, text, files}）；暂停 = stop 端点（中性保留文本已验证）。
- **前端现状**：send/stop 按钮大概率已存在（第一期 E2E 验过 Stop）。**待查实是否已接**，属"已有"而非新需求的可能性高。

### 6. 上传文件
- **后端（已通）**：`POST /nodes/apps/{app_id}/files`，第一期 E2E 覆盖过 upload。
- **前端现状**：待查——聊天输入区有没有 attach/upload UI 接到该端点。注意与「1. 文件编辑」区分：这里是"给对话带附件"，那里是"编辑配置目录"。

### 7. session 选择切换
- **后端（已通）**：`preview_sessions.py` 有 list/get session 端点。
- **前端现状**：待查有没有 session 列表 / 切换 UI。
- **两态差异**：edit 是编辑者调试会话；publish 是终端用户会话。一期路径甲 **transcript 共用一套目录**（欠债），session 持久化正题（第二期主线）会正视此边界。

### 8. 新建 session
- **后端（已通）**：create session 端点存在。
- **前端现状（线索）**：最近 i18n commit `c3c0079 "rename preview restart button to new session"` → **大概率已存在**，确认即可。

---

## 关键约束（务必守）

- **中文回复**。
- **需求讨论，不写代码**；逐项讨论、逐项确认（既定模式）。
- **别把已有前端当新需求**：先审计 `web/features/agent-v2/` + preview 会话层，标清每项 EXISTS / PARTIAL / MISSING。
- **两态语境**：一期只做 Preview(edit) + Publish 两态（Build 合并进 Preview，非承重）；路径甲不做两实例、不隔离 L3。前端要为 edit/published 两态设计，但一期共用容器。
- 结论收敛到 `docs/action/需求开发/`（前端 PRD 或追加进配置注入决策记录的前端章节）。
- 涉及权限/session/文件/多租户边界时先查安全影响。

## 已定的后端第一刀边界（前端要对齐的范围）

L1/L2 结构化注入 + L3 路线二文件能力 + env.variables + 开场白/建议问题（纯前端）+ **模型配置接线（3-管道）** + **消息链路缺口（工具实时渲染 / 限流透出 / HITL 双向通道）**。独立后续：Dify 工具桥接、RAG 检索工具、cli_tools 自动安装、agent 密钥库。对外开放前：目录快照、跨用户隔离、网络出口、平台托管+额度。
