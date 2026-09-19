> 状态: 新建 | 严重度: 低 | 日期: 2026-09-19

# Preview 与 Published 共用的会话线程组件仍使用 Preview 专属命名

## 关联

- 发现于需求: [Agent Chat assistant-ui 集成](../02-PRD/agent-chat-assistant-ui.md)
- 相关技术方案: [Agent Chat assistant-ui 集成](../03-TRD/agent-chat-assistant-ui.md)
- 代码位置:
  - 共享会话组件调用线程组件: `web/features/agent-v2/agent-detail/configure/components/preview/agent-session-chat.tsx:23,467`
  - 线程组件及其 Props 定义: `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx:477,571`
  - Preview 包装层: `web/features/agent-v2/agent-detail/configure/components/preview/agent-preview-session-chat.tsx:50-65`
  - Published 包装层: `web/app/(shareLayout)/agent/[token]/published-agent-session-chat.tsx:34-47`

## 现象

Preview 和 Published 已共用 `AgentSessionChat` 及其内部线程、消息和输入框渲染，但共享线程组件仍命名为 `PreviewThread`，文件仍为 `preview-thread.tsx`，文件头注释也仍将其描述为 Preview 专属组件。

触发方式：

1. 从 Preview 入口检查渲染链路：`AgentPreviewSessionChat` → `AgentSessionChat` → `PreviewThread`。
2. 从 Published 入口检查渲染链路：`PublishedAgentSessionChat` → `AgentSessionChat` → `PreviewThread`。
3. 对比组件名称与实际职责，可见 `PreviewThread` 已不是 Preview 专属组件。

该命名容易使维护者误以为修改只影响 Preview。实际上，对 `PreviewThread` 的样式或交互修改会同时影响 Preview 和 Published。

## 根因（已确认）

`PreviewThread` 最初用于 Preview 会话。后续 Preview 与 Published 的会话运行和渲染逻辑被收敛到 runtime-agnostic 的 `AgentSessionChat`，但底层线程组件、Props、测试文件和注释没有同步完成语义重命名。

当前唯一生产调用者是共享的 `AgentSessionChat`，因此 `PreviewThread` 中的 `Preview` 已是历史命名，不再准确表达组件边界。

## 影响面

- 爆炸半径：Agent V2 前端会话 UI 的维护和后续开发。
- 不影响当前运行功能、数据、安全或多租户边界。
- 主要风险是误判变更范围：开发者可能把共享修改当成 Preview 局部修改，遗漏 Published 的回归验证。
- 相关测试、Storybook、注释和导入路径也延续了旧命名，增加检索和理解成本。

## 处置

建议独立完成一次保持行为不变的语义重命名：

1. 将 `preview-thread.tsx` 重命名为 `agent-session-thread.tsx`。
2. 将 `PreviewThread`、`PreviewThreadProps` 分别重命名为 `AgentSessionThread`、`AgentSessionThreadProps`。
3. 同步更新生产代码、测试、Storybook、注释和相关文档中的引用。
4. 保持组件仍由共享 `AgentSessionChat` 统一调用，不复制 Preview/Published 两套线程组件。
5. 运行相关前端测试和静态检查，并分别验证 Preview 与 Published 会话界面。

修复前必须重新核对当前引用范围，避免遗漏新增调用点。该问题只做命名和职责表达修正，不应夹带线程行为或视觉样式变更。
