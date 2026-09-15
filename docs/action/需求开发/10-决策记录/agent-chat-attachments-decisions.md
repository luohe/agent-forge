# Agent 聊天附件 — 决策记录

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- 需求来源: [agent-chat-attachments](../01-需求池/agent-chat-attachments.md)
- PRD: [agent-chat-attachments](../02-PRD/agent-chat-attachments.md)
- TRD: [后端](../03-TRD/agent-chat-attachments-backend.md) / [前端](../03-TRD/agent-chat-attachments-frontend.md)
- 接口契约: [agent-chat-attachments-api](../05-接口与数据契约/agent-chat-attachments-api.md)
- 交互流程: [agent-chat-attachments](../06-交互与流程/agent-chat-attachments.md)

## ADR-1：附件是 Claude 用户消息的一部分

### 背景

Claude transcript 已持久化图片、PDF 和文本 document block。如果平台再建立长期附件资产和消息关系，会引入双重事实来源与生命周期一致性问题。

### 决策

不建立长期附件表、消息附件关系表或 PostgreSQL SessionStore。平台只管理发送前的临时上传；Claude transcript 是正式消息附件的事实来源。

### 后果

系统没有独立附件资产管理、跨消息复用和独立删除能力。临时上传不等同于长期附件。

## ADR-2：使用两阶段逐文件上传

### 背景

将多文件和消息正文放入单个 multipart 请求，会使大文件、多文件的进度、重试和取消相互耦合。

### 决策

每个文件独立上传到临时目录并取得 `upload_id`，消息发送时只提交 `upload_ids`。临时元数据放 Redis 并设置 TTL，成功交给 Claude 后清理，失败时短期保留供重试。

### 后果

前端可独立展示每个文件状态；后端必须实现不可预测 ID、归属校验、过期、幂等消费和并发状态控制。

## ADR-3：上传未完成时禁用发送

### 背景

如果先产生 pending 用户消息，则后续消息必须排队以维持 Claude 消息链顺序，显著增加前端队列和恢复复杂度。

### 决策

附件属于当前 Composer 草稿。存在 queued、uploading、retrying 或 failed 附件时禁用发送；全部附件 uploaded 后由用户主动点击发送，不自动发送。

### 后果

不会产生 pending_upload 正式消息，也不需要后续消息阻塞队列。上传失败必须重试或移除，提交函数仍需服务端和前端二次校验。

## ADR-4：Claude SDK Adapter 独占 content block 转换

### 背景

Claude Agent SDK 0.2.152 支持原始多模态输入形态，但应用层不应依赖厂商 wire shape。

### 决策

应用层使用 `RuntimeUserInput` 等内部模型；Claude SDK Adapter 将图片转为 image/base64、PDF 转为 document/base64、文本转为 document/text。

### 后果

Controller、Runtime 用例和前端不直接构造 Claude block；SDK 版本变更集中在 Adapter 和 contract probe 中处理。

## ADR-5：历史严格复用 Claude Agent SDK 当前链

### 背景

原始 transcript 可能包含重复 UUID、分支和 compact 前记录。直接扫描 JSONL 会复制 Claude 的链选择语义并依赖私有格式。

### 决策

历史摘要、图片预览和下载只基于 `get_session_messages()` 返回的 SDK 当前链。使用 `session_id + SessionMessage.uuid + block_index` 定位，不扫描 JSONL 补回旧附件。

### 后果

实现与 Claude Resume 语义一致，但 compact 后退出当前链的旧附件不保证继续访问。这是“不建立长期附件资产”的明确能力边界。

## ADR-6：仅图片提供预览

### 背景

产品只要求真实图片预览；PDF 和文本在线预览会扩大安全、渲染和资源消耗范围。

### 决策

图片支持缩略图、大图和下载；PDF、文本及其他附件只显示文件名并支持下载。

### 后果

历史列表只返回轻量摘要；非图片内容仅在用户主动下载时读取和转换。

## ADR-7：Published 按 App 与 Runtime Role 授权

### 背景

同一 Published App 下不要求附件按 Session 隔离，但仍需阻止跨 tenant、App 或 Preview/Published Runtime Role 访问。

### 决策

授权边界为 `tenant + app + runtime_role`。Session 只承担消息关联、来源追踪和 transcript 定位。

### 后果

同一 App、同一 Runtime Role 下的合法访问者不因 Session 身份产生额外附件隔离；内容接口仍须验证目标消息属于指定 Session 的 SDK 当前链。

## ADR-8：使用 24px 紧凑附件 Chip

### 背景

Claude 参考界面中的附件展示明显小于传统文件卡片；现有 Preview Composer 的发送按钮为 20px、工具项为 16px，旧 68px 文件卡片会显著撑高 Composer。

### 决策

Composer 与用户消息共用 24px 高的 AttachmentChip：16px 类型图标、12px 文件名、10px 辅助信息、12px 操作图标、6px 横向 padding、4px 内部间距、6px 圆角，单 Chip 最大宽度 240px。附件区位于正文上方，Chip 间距 6px并自动换行。图片不在 Chip 内铺开缩略图，点击后显示真实大图。

### 后果

需新建适合 Agent 聊天的紧凑展示 primitive，不能直接复用现有 68px 文件卡片；可以复用 FileTypeIcon 和 Dify 语义 token。

## ADR-9：客户端幂等 UUID 与 Claude 用户消息 UUID 分离

### 背景

当前 HTTP ACK 和 `message_accepted` SSE 都不包含 Claude 用户消息 UUID。SDK 0.2.152 probe 证明调用方指定的顶层 UUID 虽进入首次历史，但 resume 后不再位于当前链；SDK 自行生成的用户消息 UUID 才能跨 resume 稳定保留。应用主动提交的用户消息也不会作为 live `UserMessage` 回显。

### 决策

浏览器生成 UUID v4 作为 `client_message_id`，只负责请求幂等、claim 关联和乐观消息；Claude raw user envelope 不指定顶层 UUID。SDK 生成真实 `user_message_uuid`。Runner 在本轮 Result 后从 SDK 当前链识别本轮新增用户消息，通过内部完成事件和 SSE 回传 `client_message_id → user_message_uuid`。初始 HTTP ACK 中 `user_message_uuid` 为 `null`。

### 后果

乐观消息先以 `client_message_id` 为临时 ID；收到完成映射后替换为 SDK `user_message_uuid`。断线恢复以 SDK 当前链历史为准，不依赖本地映射长期持久化。Adapter 仍需从字符串输入切换到 raw async iterable user envelope 以发送附件，但不得覆盖 UUID。

## ADR-10：临时附件使用 Role 隔离本地目录与 Redis 原子 claim

### 背景

现有 Preview 文件上传写入 Workspace，不符合直接上传附件的生命周期。容器临时目录又无法支持容器重建后的短期重试。

### 决策

临时文件存放在 `{runtime_role}/{app_id}/attachments/tmp/{upload_id}`，与 Workspace、Claude 目录分离，并只读挂载给 Runner。Redis 使用 `agent:attachment_upload:{tenant_id}:{app_id}:{runtime_role}:{upload_id}`，状态为 `uploading → ready → claimed → consumed`。一条消息的全部 upload 通过 Lua/CAS 原子 claim。

### 后果

需要增加 Runner 只读 bind mount、Node 孤儿文件清理和 Redis claim lease；Redis 故障时附件发送安全关闭。

## ADR-11：App 级上传、Session 级发送和内容读取

### 背景

上传授权边界是 App/Runtime Role，上传时可能尚未创建 Session；历史附件定位则必须绑定具体 Session 和消息。

### 决策

Preview 与 Published 提供 App 级上传入口；发送和内容读取保留 Session 级路由。Node 沿用 app+role 前缀并校验可信 instance/generation；Runner 不提供上传路由，只处理已校验附件和 SDK 当前链内容读取。旧 `/preview/sessions/files` 不复用。

### 后果

外部消息请求只携带 `upload_ids`；Node 重新构造可信内部附件 DTO，浏览器不能提交路径、MIME、instance 或 generation。
