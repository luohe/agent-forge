# Agent 聊天附件 — 前端 TRD

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- PRD: [agent-chat-attachments](../02-PRD/agent-chat-attachments.md)
- 后端 TRD: [agent-chat-attachments-backend](./agent-chat-attachments-backend.md)
- 接口契约: [agent-chat-attachments-api](../05-接口与数据契约/agent-chat-attachments-api.md)
- 交互流程: [agent-chat-attachments](../06-交互与流程/agent-chat-attachments.md)
- 测试验收: [agent-chat-attachments](../08-测试验收/agent-chat-attachments.md)
- 决策记录: [agent-chat-attachments-decisions](../10-决策记录/agent-chat-attachments-decisions.md)

## 1. 概述

前端在 Agent v2 Preview 与 Published Composer 中管理消息草稿附件的选择、独立上传和展示，并将历史附件摘要映射为图片或文件卡片。附件领域模型不复用 Workspace `FileEntity`。

## 2. 本地状态模型

每个草稿附件至少包含：

```text
client_attachment_id
file
name
media_type
size
preview_url?
upload_id?
progress
status: queued | uploading | uploaded | failed
error?
```

- 图片选择后创建 object URL，并通过浏览器解码读取 `naturalWidth` / `naturalHeight`；object URL 仅用于点击 Chip 后的刷新前真实大图。
- 移除附件、切换 Session 或组件卸载时释放 object URL。
- 文件上传采用独立请求和有限并发；取消只影响对应文件。
- 重试复用同一个本地附件项，但取得新的或按后端契约恢复的 `upload_id`。

## 3. Composer 门禁

发送条件：

```text
(text 非空 OR 至少一个附件)
AND 所有附件均为 uploaded
AND 消息未在提交
```

只要存在 queued、uploading、retrying 或 failed 附件，发送按钮禁用。Enter 快捷键与 submit handler 必须执行相同校验。

不创建 pending_upload 聊天消息，不建立后续消息队列，不在上传完成后自动发送。

## 4. 发送与失败恢复

用户点击发送时冻结当前 `client_message_id + text + upload_ids`，以 `client_message_id` 生成临时乐观用户消息，并调用消息接口。Runner 完成本轮后通过 SSE 返回 SDK `user_message_uuid`，前端原位替换乐观消息 ID；若事件丢失，刷新后以 SDK 当前链历史为准。

- 成功：清空对应 Composer 草稿；保留消息展示所需的本地附件摘要。
- 失败：恢复文字和附件草稿，允许在临时上传 TTL 内重试。
- 不允许静默删除失败附件后发送剩余内容。

## 5. 上传入口与附件组件

### 上传入口

- Composer 左下角 `+` 触发操作菜单，“从计算机上传”调用隐藏的文件选择器。
- 支持从桌面拖放文件到 Composer；选择和拖放进入同一校验、排队及上传逻辑。
- `Add context` 等其他菜单项不属于本需求，不得复用聊天上传 transport。
- 菜单使用现有 Dify popover/menu primitive，支持 focus-visible、方向键/Tab、Enter 和 Escape。

### AttachmentChip

Composer 与用户消息复用同一基础 AttachmentChip 视觉，并按场景开放不同操作：

```text
[类型图标] 文件名  辅助信息  [状态/操作]
```

- 使用 Claude 风格紧凑横向 Chip；附件区域位于消息文字上方。
- Chip 固定高 24px、圆角 6px、左右 padding 6px、内部 gap 4px；类型图标 16px，文件名 12px/16px medium，辅助信息 10px/12px，关闭/重试图标 12px、操作热区 16px。
- 单个 Chip 最大宽度 240px；附件列表横纵间距均为 6px，与正文间距为 8px。
- 图片辅助信息优先显示浏览器或服务端识别的像素尺寸；历史摘要尺寸缺失时只显示文件名，不为补齐尺寸主动下载图片。PDF、文本可显示格式或文件大小。
- 文件名过长时单行截断，并通过 tooltip 提供完整名称。
- 多附件保持选择顺序，使用 flex-wrap 自动换行，不制造 Composer 或消息区横向滚动。
- Composer Chip 显示上传进度、失败、重试、取消和移除；正式消息 Chip 不显示这些草稿操作。
- 图片 Chip 点击打开真实图片 Lightbox/Dialog；PDF、文本 Chip 点击下载，不打开预览。

## 6. 消息展示

### 刷新前

- 图片 Chip 使用本地 object URL 作为点击后的真实大图来源；Chip 本身不铺开图片缩略图。
- PDF、文本等 Chip 显示原始文件名。
- 发送成功消息提供下载入口；若后端消息 UUID 尚未可用，可在历史同步后启用内容接口下载，不能继续依赖已消费的临时上传 URL。

### 刷新后

历史 DTO 中：

- `kind=image`：使用内容接口 URL 加载真实图片；点击打开大图。
- `kind=document`：只渲染文件名和下载按钮，不预取正文。
- `previewable=false`：不得尝试内联渲染。
- `downloadable=false`：显示不可用状态，不触发下载请求。

附件摘要需贯穿历史 DTO、`projectHistory`、assistant-ui message part 转换和消息组件。

## 7. 组件与复用

可复用已有上传视觉组件的缩略图、文件卡片、进度和失败样式，但应建立 Agent 聊天专用状态模型和 transport：

- 不复用旧 Workspace 上传语义。
- 不把服务端路径作为消息附件引用。
- Preview 与 Published 共享展示组件，使用各自认证 transport。

## 8. 修改范围

主要改动预计涉及：

- Preview/Published Composer 附件入口和草稿状态。
- 独立临时上传 transport。
- 消息请求从旧 `files` 收敛为 `upload_ids`。
- 历史消息附件摘要类型与恢复逻辑。
- preview message converter 和附件展示组件。
- 图片大图与下载交互。

实际文件清单必须在实现前结合当前代码重新核对。

## 9. 配置变更

前端从统一配置读取数量、大小和允许类型，用于选择前提示；后端校验仍是权威。上传并发固定为 3 个，其余排队；单条消息最多选择 5 个附件。图片限制 7 MiB 和 8000 × 8000 px，PDF 限制 15 MiB/100 页，UTF-8 文本限制 256 KiB，单文件上传超时 5 分钟。

## 10. 验证方式

- Composer 附件状态和发送门禁单测。
- 多文件独立进度、取消、失败、重试和移除测试。
- submit handler 竞态与快捷键绕过测试。
- 乐观消息发送成功/失败恢复测试。
- 历史图片、PDF、文本摘要转换测试。
- object URL 创建和释放测试。
- Preview/Published 真实浏览器上传、发送、刷新、图片大图和下载验收。

## 11. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 按钮状态与 submit 竞态 | 发送未完成附件 | 单一派生条件 + submit 二次校验 |
| object URL 泄漏 | 浏览器内存增长 | 移除、切换、卸载时统一 revoke |
| 发送失败丢草稿 | 用户需重新选择文件 | 保留草稿和 TTL 内 upload_id |
| 实时与历史结构分叉 | 刷新前后视觉不一致 | 统一附件展示模型和组件 |
