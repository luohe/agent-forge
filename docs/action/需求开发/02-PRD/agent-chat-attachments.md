# Agent 聊天附件 PRD

> 状态: 已确认 | 日期: 2026-09-15

## 关联文档

- 需求来源: [agent-chat-attachments](../01-需求池/agent-chat-attachments.md)
- Preview UI 基线: [agent-preview-claude-native-ui](./agent-preview-claude-native-ui.md)
- 会话历史基线: [agent-session-history](./agent-session-history.md)
- TRD: [后端](../03-TRD/agent-chat-attachments-backend.md) / [前端](../03-TRD/agent-chat-attachments-frontend.md)
- 接口契约: [agent-chat-attachments-api](../05-接口与数据契约/agent-chat-attachments-api.md)
- 交互流程: [agent-chat-attachments](../06-交互与流程/agent-chat-attachments.md)
- 测试验收: [agent-chat-attachments](../08-测试验收/agent-chat-attachments.md)
- 决策记录: [agent-chat-attachments-decisions](../10-决策记录/agent-chat-attachments-decisions.md)

## 1. 背景与目标

当前 Composer 附件入口仍禁用，上游虽存在旧式文件引用和上传旁路，但附件没有完整进入 Claude Runtime，历史投影也会丢弃 image/document block。

目标是在 Preview 与 Published 聊天中形成完整闭环：选择附件、临时上传、随消息发送给 Claude、聊天中展示、刷新后恢复及下载。

## 2. 产品原则

1. **附件属于用户消息**：附件不是平台长期管理的独立资产。
2. **消息完整后再发送**：当前草稿存在上传中或失败附件时禁用发送。
3. **逐文件上传**：大文件或多文件不与消息正文通过单个 multipart 请求一次提交。
4. **历史轻量投影**：列表只返回展示所需摘要，内容按需读取。
5. **严格复用 SDK 当前链**：不扫描原始 JSONL 恢复已离开当前链的附件。
6. **与 Workspace 分离**：直接上传附件不复制到 Workspace，也不承载 Workspace 文件引用语义。

## 3. 用户故事

- 作为用户，我可以选择一个或多个附件，并看到每个文件的上传进度、取消、失败和重试状态。
- 作为用户，附件上传期间我可以继续编辑文字，但不能发送不完整的消息。
- 作为用户，我发送图片后能在聊天中看到真实图片并打开大图。
- 作为用户，我发送 PDF 或文本文件后能看到原始文件名并下载。
- 作为用户，刷新页面后仍能在 SDK 当前链范围内看到图片、文件名并下载附件。

## 4. 功能范围

### 4.1 Composer 与上传

- 每个文件独立上传；前端最多并发上传 3 个，其余排队。
- 单条消息最多 5 个附件；附件编码后总量最多 24 MiB。
- 图片原始文件最大 7 MiB、尺寸最大 8000 × 8000 px；PDF 最大 15 MiB 且最多 100 页；UTF-8 文本最大 256 KiB。
- 单文件上传超时 5 分钟，临时上传有效期 1 小时。
- 附件显示在当前 Composer 草稿内部，不预先生成正式聊天消息。
- 每个附件至少支持 `queued`、`uploading`、`uploaded`、`failed` 状态，以及取消、移除和失败重试。
- 当前草稿存在 `queued`、`uploading`、`retrying` 或 `failed` 附件时，发送按钮禁用。
- 用户必须等待全部附件上传成功，或移除失败附件后才能发送。
- 提交函数必须二次校验，不能只依赖按钮禁用状态。
- 默认不记录“上传完成后自动发送”，消息必须由用户在附件全部成功后主动发送。

### 4.2 消息发送

发送请求包含文本和已上传附件的 `upload_ids`。客户端不得提交服务端路径、可信 MIME 或任意附件 metadata。

消息只有在完整交给 Claude 后才成为正式历史消息。成功后清理临时上传；失败时短期保留以支持用户重试。

### 4.3 上传入口与附件视觉

- Composer 左下角 `+` 打开操作菜单，本需求提供“从计算机上传”入口。
- 该入口只表示直接上传本机文件，不与 `Add context`、Workspace 或 `@文件` 混用。
- 同时支持文件选择器和从桌面拖放文件；菜单支持键盘焦点、Enter 选择和 Escape 关闭。
- Composer 和用户消息统一使用 Claude 风格紧凑附件 Chip，不在消息容器内直接铺开大缩略图。
- 附件 Chip 位于文字上方；多附件保持选择顺序横向排列，空间不足时换行。
- 图片 Chip 显示文件名和像素尺寸；PDF、文本等文件 Chip 显示文件名，可附带文件大小。

### 4.4 聊天展示

| 阶段 | 图片 | PDF、文本等文件 |
|---|---|---|
| 上传中 | Chip + 文件名/尺寸 + 上传状态 | Chip + 原始文件名 + 上传状态 |
| 已上传未发送 | Chip + 文件名/尺寸，可移除 | Chip + 原始文件名，可移除 |
| 发送成功未刷新 | 消息顶部 Chip，点击查看真实大图/下载 | 消息顶部 Chip，显示文件名并可下载 |
| 刷新后 | 同款 Chip，通过内容接口查看真实大图 | 同款 Chip，通过历史摘要显示文件名 |

草稿 Chip 提供取消、移除、失败和重试操作；正式用户消息中的 Chip 不显示草稿操作。只有图片支持真实大图预览；PDF、文本及其他非图片附件不提供在线预览。

### 4.5 历史恢复与下载

- 后端通过 Claude Agent SDK 当前链读取用户消息的有序 content blocks。
- text block 投影为消息正文；image/document block 投影为附件摘要，并保留原始 `block_index`。
- 历史 API 不返回 `source.data`、Base64、PDF 内容或文本正文。
- 图片通过独立内容接口以内联方式加载缩略图和大图。
- 所有附件均可通过内容接口以下载方式返回。
- PDF、文本优先使用 document `title` 作为文件名；图片无原始文件名时使用受控合成名称。

## 5. 安全与授权

- Published 授权边界是 `tenant + app + runtime_role`，同一 App 内不要求 Session 级附件隔离。
- Session 仅用于消息关联、来源追踪和 transcript 定位。
- 每次内容读取必须验证 App/角色归属、Session、消息 UUID 属于 SDK 当前链、block index 和附件类型。
- 服务端校验 MIME、编码、响应大小并清洗下载文件名。
- Base64 仅是编码，不能作为保密措施。

## 6. 非目标与能力边界

- 不建立长期附件资产表或消息附件关系表。
- 不引入 PostgreSQL SessionStore。
- 不提供附件跨消息复用、独立列表或生命周期管理。
- 不保证 compact 后退出 SDK 当前链的旧附件继续预览或下载。
- 不读取原始 JSONL 绕过 SDK 当前链语义。
- 不包含 Workspace 上传、Workspace 文件管理或 `@文件`。

## 7. 验收标准

- 上传期间发送按钮禁用；全部附件成功后恢复可发送状态。
- 任一附件失败时消息不能提交，重试成功或移除后可发送。
- 多附件逐个或有限并发上传，单个失败不丢失其他附件状态。
- Claude 收到的图片、PDF、文本附件分别形成正确 content block。
- 刷新后，SDK 当前链中的图片显示真实图片，PDF/文本显示文件名。
- 图片支持大图和下载；PDF/文本只支持下载。
- 历史列表响应不含附件正文或 Base64。
- compact 后已退出 SDK 当前链的附件按明确降级展示，不伪装为可下载。
- Preview 与 Published 均执行各自可信身份和 App/角色边界校验。
