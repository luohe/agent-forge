# Claude Agent SDK Python 文档提取记录

源文档：`docs/action/API文档/python.md`

本目录不保存完整源文档副本；`.claude/source/claude-agent-sdk/python.md` 如曾存在，应视为重复副本并移除，避免与 `docs/action/API文档/python.md` 漂移。

## 目标

避免 Agent SDK 相关任务每次完整读取大文档。通过索引和速查表实现：

```text
先读索引 → 再读速查 → 必要时按行号/关键词读取源文档片段
```

## 当前提取日期

2026-08-04

## 已提取内容

- headings 和章节行号。
- query vs ClaudeSDKClient 对比。
- query 签名和基本返回。
- ClaudeSDKClient 核心方法。
- ClaudeAgentOptions 高频字段。
- PermissionMode、CanUseTool、PermissionResult。
- Message/UserMessage/AssistantMessage/ResultMessage。
- Error types。
- MCP server config。
- HookEvent/HookCallback/HookMatcher。

## 未完整提取内容

以下内容仅索引，未在速查表完整展开：

- 全部 tool input/output types。
- 所有 session management helper 的完整签名。
- 完整 sandbox configuration。
- 所有 advanced examples。
- 所有 hook input subclasses。

需要时按 `python-sdk-index.md` 回源文档读取片段。

## 索引是否需要重新生成

当前不需要重新生成索引，因为 `python-sdk-index.md` 和 `python-sdk-cheatsheet.md` 是刚从当前 `docs/action/API文档/python.md` 提取生成的。

需要重新生成或校准的情况：

- `docs/action/API文档/python.md` 被替换或大幅更新。
- 行号发生大范围变化，导致索引定位不准确。
- 新增 TypeScript SDK 或其他 SDK 文档。
- Agent SDK 接入中发现 cheatsheet 缺少高频主题。
- 当前安装 SDK 版本与文档行为不一致。

## 使用注意

- `python-sdk-cheatsheet.md` 是 convenience summary，不是 source of truth。
- 写真实 SDK 调用代码前必须回源文档确认精确签名。
- 如果当前安装 SDK 版本与文档不一致，标记 open question，不要凭记忆修正。
- Dify/AgentForge 项目事实仍以当前代码为准，SDK 文档只决定 SDK 用法。
