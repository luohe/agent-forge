# Agent 聊天附件 — 测试验收

> 状态: 进行中（代码与自动化测试完成，真实长服务验收待执行） | 日期: 2026-09-16

## 关联文档

- PRD: [agent-chat-attachments](../02-PRD/agent-chat-attachments.md)
- TRD: [后端](../03-TRD/agent-chat-attachments-backend.md) / [前端](../03-TRD/agent-chat-attachments-frontend.md)
- 接口契约: [agent-chat-attachments-api](../05-接口与数据契约/agent-chat-attachments-api.md)
- 交互流程: [agent-chat-attachments](../06-交互与流程/agent-chat-attachments.md)
- 决策记录: [agent-chat-attachments-decisions](../10-决策记录/agent-chat-attachments-decisions.md)

## 1. Composer 与上传

- [ ] Composer 左下角 `+` 打开操作菜单，“从计算机上传”可打开系统文件选择器。
- [ ] 支持桌面文件拖放；拖放与文件选择使用相同校验和上传队列。
- [x] 直接上传与 `Add context`、Workspace、`@文件` 不混用 transport 或语义。
- [ ] 上传菜单支持键盘焦点、Enter 选择、Escape 关闭和明确 focus-visible。
- [x] 图片、PDF、文本可逐文件上传，最多 3 个并发，其余排队。
- [x] 单条消息最多 5 个附件，第 6 个附件在上传前被拒绝并明确提示。
- [x] 每个文件独立展示排队、进度、成功、失败、重试、取消和移除状态。
- [x] Composer 中附件使用 24px 高紧凑 Chip 并位于文字上方，不直接铺开图片缩略图。
- [x] Chip 使用 16px 类型图标、12px 文件名、10px 辅助信息、12px 操作图标、16px 操作热区、6px 横向 padding、4px 内部 gap 和 6px 圆角；最大宽度 240px。
- [ ] 图片 Chip 有尺寸时显示 `width×height`，尺寸缺失时只显示文件名；其他文件 Chip 显示原始文件名，可附带格式或大小。
- [ ] 多附件保持选择顺序，窄宽度下自动换行且不制造横向溢出。
- [ ] 长文件名截断但可通过 tooltip 查看完整名称。
- [x] 任一附件 queued/uploading/retrying/failed 时发送按钮禁用。
- [x] Enter 和 submit handler 不能绕过发送门禁。
- [x] 全部附件 uploaded 后，文本或附件至少一个非空即可发送。
- [x] 失败附件必须重试或移除，不会静默忽略。
- [x] 上传完成后不会自动发送。
- [ ] 移除、切换 Session 和卸载会释放图片 object URL。

## 2. 临时上传安全与生命周期

- [x] `upload_id` 不可预测并绑定 tenant、app、runtime role。
- [x] 客户端不能提交服务器路径、伪造 MIME 或任意可信 metadata。
- [x] 过期、跨 App、跨 tenant、跨 runtime role 的 upload 按资源隐藏语义拒绝。
- [x] 同一 upload 并发消费只有一次成功；相同 client_message_id 重试保持幂等。
- [x] 多个 upload 通过一次原子操作全部 claim；任一 upload 无效时一个也不改变，整条消息不进入 Claude。
- [x] Redis 不可用时附件发送安全关闭，不跳过附件继续发送。
- [x] 临时文件位于 runtime role 隔离的 App `attachments/tmp`，不进入 Workspace 或 Claude 目录；Runner 只能只读访问。
- [x] Claude 接收成功后临时文件被清理，Redis 保留短期 consumed tombstone 后删除。
- [x] 消息失败时 claimed 回到 ready，在 TTL 内可重试；过期后明确失败。
- [ ] Node 周期清理无 Redis 记录的孤儿 `.part` 和 `payload`。
- [ ] 清理失败由 TTL 兜底且有可观测记录。

## 3. Runtime 与 Claude 契约

- [x] 图片构造成 image/base64 block，MIME 正确。
- [x] PDF 构造成 document/base64 block，保留安全 title。
- [x] 文本按 UTF-8 构造成 document/text block，保留安全 title。
- [x] 文本与附件 block 顺序符合接口契约，多附件顺序稳定。
- [x] Claude wire shape 只存在于 Adapter，应用层使用内部 Runtime 输入模型。
- [x] SDK 0.2.152 contract probe 证明调用方 UUID 跨 resume 不稳定、SDK 生成 UUID 跨 resume 稳定，并确认应用主动提交的用户消息不会作为 live `UserMessage` 回显。
- [x] 图片超过 7 MiB 或 8000 × 8000 px、PDF 超过 15 MiB 或 100 页、UTF-8 文本超过 256 KiB时，在进入 Claude 前拒绝。
- [x] 附件编码后总量超过 24 MiB 时整条消息拒绝，不能部分发送。
- [x] 不支持的 MIME、扩展名、魔数或非严格 UTF-8 文本在进入 Claude 前拒绝。

## 4. 即时消息展示

- [x] 用户消息顶部使用与 Composer 一致的附件 Chip 视觉，正文位于附件区域下方。
- [x] 多附件保持原始顺序并自动换行；正式消息不显示取消、移除或重试操作。
- [ ] 发送成功未刷新时，点击图片 Chip 可打开真实大图并下载。
- [x] PDF、文本等 Chip 只显示文件名并下载，不出现预览入口。
- [x] 消息提交失败时恢复文字和附件草稿，可在 TTL 内重试。
- [x] 乐观消息先使用 `client_message_id`，完成事件返回 SDK `user_message_uuid` 后原位替换；事件丢失时刷新以 SDK 当前链收敛。
- [x] 发送中的重复点击被阻止。

## 5. 历史与刷新

- [x] 历史只使用 Claude Agent SDK `get_session_messages()` 当前链。
- [x] 用户 list content 中的 text、image、document 均被正确投影。
- [x] `block_index` 保留原始 content 数组索引和顺序。
- [x] 历史 DTO 不包含 Base64、PDF 内容或文本正文。
- [ ] Claude image block 缺少 width/height 时摘要返回 null，历史列表不为补齐尺寸逐图下载或解码。
- [ ] 刷新后保持与发送前相同的附件 Chip 视觉，不因历史恢复切换为不同卡片布局。
- [ ] 刷新后点击图片 Chip，通过内容接口打开真实大图并可下载。
- [x] 刷新后 PDF、文本 Chip 显示 document title 文件名并可下载。
- [x] 图片无原始文件名时使用 UUID、block index 和受控扩展名合成。
- [x] compact 后退出 SDK 当前链的附件不被 JSONL 扫描旁路恢复。

## 6. 内容接口与下载

- [x] 使用 session_id、用户消息顶层 UUID、block_index 定位。
- [x] 消息不属于 SDK 当前链、索引越界或 block 非附件时返回 404。
- [x] Base64 使用严格校验，文本按 UTF-8 返回。
- [x] 图片预览使用受控 MIME 和 inline；图片大图内容真实可见。
- [x] PDF、文本等始终使用 attachment，不以内联方式渲染。
- [x] 所有附件可使用清洗后的文件名下载。
- [x] 响应包含 `X-Content-Type-Options: nosniff`。
- [x] HTML、SVG 等主动内容不能以内联方式返回。
- [x] 响应大小超过限制时拒绝，不返回截断且可误保存的文件。

## 7. Preview 与 Published

- [x] Preview 执行 Console 登录、tenant、Agent/App owner chain 校验。
- [x] Published 执行终端身份、tenant、App 和 runtime role 校验。
- [ ] 同一 Published App、同一 runtime role 不额外按 Session 隔离附件授权。
- [x] Session 仍必须正确定位目标 SDK 当前链消息。
- [x] Preview 与 Published 不混用临时 upload 或 transcript 内容。
- [x] Preview/Published 使用 App 级上传、Session 级发送与内容读取；Node 校验可信 instance/generation，Runner 不暴露上传接口。
- [x] 旧 `/preview/sessions/files` 不被聊天附件复用。

## 8. 发布门禁

以下任一项未满足不得发布：

- 上传中或失败附件可以绕过门禁发送。
- 消息可部分消费 upload 并以缺附件状态进入 Claude。
- 历史列表返回 Base64 或附件正文。
- 内容接口未验证 SDK 当前链、block index 或 App/角色归属。
- PDF、文本、HTML 或 SVG 可被不受控地 inline 渲染。
- 实现建立长期附件表、复制到 Workspace 或扫描原始 JSONL 绕过已确认边界。

## 9. 本地验证记录

- SDK 0.2.152 contract probe：2 passed；确认调用方 UUID 跨 resume 不稳定、SDK UUID 稳定。
- 后端附件相关定向测试：343 passed。
- 前端 Preview/Published 共用会话与附件测试：25 files / 271 tests passed。
- 附件消息渲染回归：19 files / 249 tests passed；用户附件改用 assistant-ui 支持的 data part，真实 tool-call 仍仅用于 Assistant 工具调用。
- 前端 TSS：4401 passed。
- E2E 场景与步骤静态检查通过；未启动长服务，真实 Preview/Published 浏览器链路未执行。
- Redis Lua 真实容器测试未执行：本地 Docker daemon 未启动；fake Redis 原子契约测试已通过。
