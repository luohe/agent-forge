> 状态: 已完成 | 日期: 2026-10-14 | 口径: 第一阶段已验收（时间线至主题响应式，含 Task 卡片）| 用途: 需求入口

# Agent Preview 对齐 Claude 原生聊天样式

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)
- PRD: [agent-preview-claude-native-ui](../02-PRD/agent-preview-claude-native-ui.md)
- 已交付界面基线: [agent-preview-chatgpt-ui](./agent-preview-chatgpt-ui.md)
- assistant-ui 接入基线: [agent-chat-assistant-ui](./agent-chat-assistant-ui.md)
- 相邻缺陷: [任务规划清单呈现](../11-系统缺陷/agent-preview-todo-plan-surface.md)
- 相邻缺陷: [后台任务生命周期呈现](../11-系统缺陷/agent-preview-task-lifecycle-surface.md)

## 一句话需求

以用户提供的 Claude 原生聊天截图为视觉基准，在不改变 Agent Preview 现有消息与工具数据链路的前提下，依次对齐时间线、工具卡片、消息排版、输入区、主题和响应式样式。

## 优先级

**P0（当前界面精修）**。

需求内部必须按以下顺序推进：

1. **Phase 1 / P0：时间线样式与行为**；
2. Phase 2 / P1：工具调用卡片与 IN/OUT；
3. Phase 3 / P2：Assistant 正文、Markdown 与消息布局；
4. Phase 4 / P3：Composer 输入区域；
5. Phase 5 / P4：交互反馈、主题与响应式；
6. Phase 6 / P5：Thinking、附件、引用等扩展形态。

**Phase 1 是硬门禁：时间线未验收前，不进入后续阶段。** 当前时间线、工具 IN/OUT、消息排版、Composer、主题与响应式 UI 已完成本轮收敛，并补齐运行中立即提交、多 run FIFO 与停止 pending 链路。Task List 专用卡片已完成代码、自动化测试和真实 Preview 验收，实时和刷新历史共用统一投影，失败或无法解析的 Task 调用保留通用诊断卡；验收记录见 [agent-preview-todo-plan-surface](../11-系统缺陷/agent-preview-todo-plan-surface.md)。

## 当前基线

当前实现不是空白起步，已经具备：

- Assistant 文本与工具调用的纵向节点；
- `text`、`running`、`done`、`error` 四类状态点；
- 同一 Assistant 消息内的 rail；
- 连续 Assistant 消息之间的 seam；
- 遇 User 消息时断开时间线；
- 基于真实 `PreviewThread` 和真实工具卡片的 Storybook 场景；
- 时间线节点与工具-only 消息的单元测试。

当前已确认的首要缺陷：末节点 rail 的隐藏选择器作用于错误元素，单节点或末节点可能残留尾线。

## 范围

- Agent v2 配置页的 Preview 聊天区域；
- User/Assistant 消息、工具调用、时间线和 Composer 的视觉与局部交互；
- 浅色、深色及窄面板场景；
- 与样式契约直接相关的 Storybook 和测试。

## 非范围

- 不更换 assistant-ui runtime；
- 不修改 SSE、session、工具调用等数据协议；
- 不在本需求中补齐后台任务生命周期或 Task 清单的数据建模；
- 不改 build 旧聊天路径和共享 `@/app/components/base/chat`；
- 不在截图确认前凭空添加 Claude 未展示的新能力。

## 启动条件

- 用户提供 Claude 原生聊天区域截图；
- 对截图中的目标状态、主题、窗口宽度和关键交互达成一致；
- 每阶段实施前，从截图提取可验收的布局、颜色、尺寸和状态规则。
