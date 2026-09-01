# Preview 会话列表刷新（发消息/建会话后不更新）

> 状态: 已完成 | 日期: 2026-09-01

## 关联文档

- 拆分来源: [agent-config-injection](./agent-config-injection.md)（E2E 验证时发现）
- 相关需求: [agent-preview-session-resume](./agent-preview-session-resume.md)、[agent-session-history](./agent-session-history.md)、[agent-preview-chatgpt-ui](./agent-preview-chatgpt-ui.md)、[agent-chat-assistant-ui](./agent-chat-assistant-ui.md)
- 已于 agent-config-injection 收尾时修复（列表在一轮对话完成后刷新，见其任务拆解"实现补记"）。

---

## 一句话

修复 Preview 面板的会话列表在「发首条消息懒创建新会话」或「建会话」后**不自动刷新**的问题：新会话已在后端持久化，但左侧列表仍显示「暂无会话」，必须手动刷新页面才出现。

## 优先级

**P2 前端体验 bug**——不丢数据（会话和消息后端都正确持久化），但用户以为会话没建成功，体验割裂。

## 复现（实证，2026-09-01）

1. Preview 面板对一个新 agent 发送首条消息。
2. 前端懒创建会话：`POST /preview/sessions` 201 → `POST /preview/sessions/{id}/messages` 200，agent 正常回复。
3. 后端确认会话存在（Node Agent `/nodes/apps/{app_id}/sessions` 返回该 session）。
4. **但左侧会话列表仍显示「暂无会话」**；手动刷新页面后会话才出现（`stillEmpty` 由 true 变 false）。

## 根因（已定位）

`web/features/agent-v2/agent-detail/configure/components/preview/session-list.tsx:59-76` 的列表拉取 effect **依赖数组只有 `[agentId, transport]`**：

```js
useEffect(() => {
  transport.listSessions(agentId).then(setSessions)...
}, [agentId, transport])
```

列表只在**组件挂载 / 换 agent** 时拉一次。发消息、建会话都不改变 `agentId`，也没有任何「数据已变、请重拉」的信号通道通知这个列表，因此列表停留在发送前状态。

**深层原因**：session 列表是**手写 `useState` + `useEffect` + `transport.listSessions`** 的数据获取，游离于项目主流的 react-query（`consoleQuery`）体系之外——没有中央缓存与 `invalidateQueries` 失效机制，所以拿不到「消息发送成功」这个跨组件事件。

## 范围

### 做

- 让会话列表在下列时机自动刷新：首条消息懒创建会话后、显式新建会话后、（可选）会话标题/更新时间变化后。
- 二选一实现路径（TRD 阶段定）：
  - **方案 A（小、治标）**：给 `AgentPreviewSessionList` 增加 refresh 信号（如 `refreshKey` prop 或暴露 `refetch`），由父层在消息/会话 mutation 成功后触发。
  - **方案 C（大、治本，推荐方向）**：把 `listSessions` 迁移到 react-query，消息/建会话的 mutation `onSuccess` 中 `invalidateQueries` 对应 queryKey，让列表随缓存失效自动重拉，与项目 `consoleQuery` 体系统一。

### 不做

- 不改后端会话持久化逻辑（后端无责，已验证正确）。
- 不借机重构整个 Preview 会话数据流（除非选方案 C 且评估可控）。

## 退出条件

- 发首条消息 / 新建会话后，**无需手动刷新**，左侧列表即时出现新会话。
- 会话切换、pending session（`pending-session-notice`）等既有行为不回归。

## 待核实项（启动时回查）

- 消息发送成功的回调在哪一层组件（`right-panel-chat.tsx` / `chat-session.tsx` / `hooks/use-agent-session.ts`），refresh 信号或 invalidate 应挂在哪。
- `transport.listSessions` 是否被多处复用；迁 react-query 时的 queryKey 设计与影响面。
- 是否存在既有的轮询/延迟刷新（本次实测未见，需代码确认以免重复）。
