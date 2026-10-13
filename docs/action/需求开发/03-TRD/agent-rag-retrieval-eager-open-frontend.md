# eager 知识预置状态 — 前端 TRD

> 状态: 已完成 | 日期: 2026-10-13

## 关联文档

- 后端: [eager 知识检索打开时序](./agent-rag-retrieval-eager-open-backend.md)
- 决策记录: [eager 的 actor 在 events 打开时写入](../10-决策记录/agent-rag-retrieval-eager-open-actor.md)

## 概述

会话订阅开始后、首帧到达前，聊天区显示「正在预置知识」。后端 seed 里的知识终态把它收成就绪、失败或隐藏。无 eager 的会话收到 `knowledge_none` 后收起，不从「没有事件」推断。

## 状态

状态放在 `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`。`parseSessionEvent` 只解析行，不维护这台状态机。

| 状态 | 进入条件 |
|---|---|
| `loading` | 开始订阅 events |
| `ready` | `system_type=knowledge_ready` |
| `failed` | `system_type=knowledge_failed`，带 `reason` |
| 隐藏 | `system_type=knowledge_none` |

这三类加入 `NON_NOTICE_SYSTEM_TYPES`，不进现有 system notice 横幅。

展示在 `preview-thread.tsx`，数据从 `use-agent-session` 经 `agent-session-chat.tsx` 传入。文案走 `web/i18n`，补齐已有 locale。

## 验证方式

`use-agent-session` 单测：订阅开始为 loading；三种 `system` 事件分别变成 ready、failed、隐藏；这三类不进入 `systemNotices`。
