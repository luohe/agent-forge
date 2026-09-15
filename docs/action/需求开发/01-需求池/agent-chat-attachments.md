# Agent 聊天附件

> 状态: 已完成 | 日期: 2026-09-16 | 用途: 需求入口

## 关联文档

- 路线图: [roadmap](../00-总体规划/roadmap.md)
- PRD: [agent-chat-attachments](../02-PRD/agent-chat-attachments.md)
- TRD: [后端](../03-TRD/agent-chat-attachments-backend.md) / [前端](../03-TRD/agent-chat-attachments-frontend.md)
- 接口契约: [agent-chat-attachments-api](../05-接口与数据契约/agent-chat-attachments-api.md)
- 交互流程: [agent-chat-attachments](../06-交互与流程/agent-chat-attachments.md)
- 测试验收: [agent-chat-attachments](../08-测试验收/agent-chat-attachments.md)
- 决策记录: [agent-chat-attachments-decisions](../10-决策记录/agent-chat-attachments-decisions.md)

## 一句话需求

在 Agent v2 Preview 与 Published 聊天中支持直接上传图片、PDF 和文本附件：附件作为当前草稿消息的一部分独立上传，全部上传成功后才能发送；Claude transcript 作为消息附件事实来源，刷新后严格通过 Claude Agent SDK 当前链恢复图片预览、文件名和下载能力。

**优先级**：中（第二期聊天可用性）。

## 已确认范围

- 文件逐个上传或有限并发上传，每个文件具有独立进度、取消、失败和重试状态。
- 上传中的附件依赖当前草稿消息存在；存在未完成或失败附件时发送按钮禁用。
- 消息请求只提交服务端签发的 `upload_id`，不接收客户端路径或任意附件 metadata。
- 图片在发送前、发送后和刷新后均展示真实图片；支持缩略图、大图和下载。
- PDF、文本文件不预览，只显示文件名并支持下载。
- 图片、PDF、文本由 Claude SDK Adapter 转换为 Claude 用户消息 content blocks。
- 历史列表只返回附件摘要，不返回 Base64、PDF 内容或文本正文。
- 不建立长期附件表、消息附件关系表或 PostgreSQL SessionStore。
- 不复制到 Workspace，不讨论 `@Workspace` 文件引用。
- Published 授权边界为 `tenant + app + runtime_role`；同一 App 不要求 Session 级附件隔离。

## 非目标

- compact 后已退出 SDK 当前链的附件永久可访问。
- PDF 或文本在线预览。
- 独立附件资产管理、附件列表、跨消息复用和独立删除。
- 从原始 transcript JSONL 扫描并补回 SDK 当前链不可见的附件。
- Workspace 文件上传、Workspace CRUD 或 `@文件`。
