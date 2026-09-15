# Agent 聊天附件 — 交互流程

> 状态: 已确认 | 日期: 2026-09-15

## 关联文档

- 需求来源: [agent-chat-attachments](../01-需求池/agent-chat-attachments.md)
- PRD: [agent-chat-attachments](../02-PRD/agent-chat-attachments.md)
- 前端 TRD: [agent-chat-attachments-frontend](../03-TRD/agent-chat-attachments-frontend.md)
- 后端 TRD: [agent-chat-attachments-backend](../03-TRD/agent-chat-attachments-backend.md)
- 接口契约: [agent-chat-attachments-api](../05-接口与数据契约/agent-chat-attachments-api.md)
- 测试验收: [agent-chat-attachments](../08-测试验收/agent-chat-attachments.md)
- 决策记录: [agent-chat-attachments-decisions](../10-决策记录/agent-chat-attachments-decisions.md)

## 1. 上传入口

1. 用户点击 Composer 左下角 `+`，打开操作菜单。
2. 选择“从计算机上传”，打开系统文件选择器；也可将桌面文件直接拖到 Composer。
3. 文件选择和拖放使用同一套类型、数量、大小校验及上传队列。
4. `Add context` 等其他菜单项不属于直接上传附件，不进入本流程。
5. 菜单支持键盘焦点、Enter 选择及 Escape 关闭。

## 2. Composer 草稿

附件位于当前 Composer 草稿内部，与输入文字共同组成待发送消息：

```text
选择文件
  → 创建本地附件项
  → 独立上传并显示状态
  → 用户继续编辑文字
  → 全部上传成功后允许发送
```

### 附件状态

```text
queued → uploading → uploaded
                  ↘ failed → retrying → uploaded
                  ↘ canceled/removed
```

- `queued`、`uploading`、`retrying`、`failed`：发送按钮禁用。
- 全部为 `uploaded`：按文本或附件非空规则启用发送。
- 取消或移除：从当前草稿附件列表删除，并重新计算发送条件。
- 失败附件不能被静默忽略，用户必须重试或移除。

发送函数必须再次校验附件状态，防止快捷键或异步竞态绕过按钮门禁。

## 3. 上传时展示

- 附件以 Claude 风格紧凑 Chip 显示在 Composer 文字上方，不直接铺开大缩略图。
- 图片 Chip 显示文件名和像素尺寸；本地 object URL 仅作为点击后的真实大图来源。
- PDF、文本等 Chip 显示原始文件名，可附带格式或大小。
- 多个 Chip 保持选择顺序横向排列，空间不足时自动换行。
- Composer Chip 支持移除、取消、失败和重试；文件名过长时截断并可查看完整名称。
- 文件逐个上传或有限并发上传；每个文件的失败不覆盖其他文件状态。
- 用户切换 Session 或离开页面时，未发送草稿不成为正式消息；前端应取消仍可取消的上传并释放 object URL。

## 4. 发送

```text
全部附件 uploaded
  → 用户点击发送
  → 冻结本次 text + upload_ids
  → 以 client_message_id 创建本地乐观用户消息
  → 后端校验并交给 Claude
  → Result 后回传 SDK user_message_uuid 并替换乐观 ID
  → 成功后清空 Composer
```

- 上传未完成时不接受“发送后等待上传”的行为，也不记录自动发送意图。
- 消息提交失败时保留可重试的文本和附件展示信息；后端临时上传在 TTL 内保留。
- 后端确认 Claude 接收后清理临时文件和 Redis 记录。

## 5. 发送成功后的即时展示

- 用户消息容器顶部显示附件 Chip，正文位于附件区域下方；附件与正文通过间距或分隔线形成清晰层级。
- 多个附件保持原始选择顺序并自动换行。
- 图片 Chip 显示文件名和尺寸，点击查看真实大图或下载。
- PDF、文本等 Chip 显示原始文件名，点击下载，不打开预览。
- 正式消息 Chip 不显示取消、移除或重试操作。
- 本地 object URL 仅作为刷新前的显示优化，不是历史事实来源；生命周期结束时必须释放。

## 6. 刷新后的展示

后端通过 Claude Agent SDK 当前链返回消息正文和附件摘要：

- 图片：前端调用内容接口加载真实图片，作为缩略图和大图来源。
- PDF、文本等：前端只使用摘要中的文件名渲染文件卡片，不自动加载正文。
- 历史摘要不包含 Base64、PDF 内容或文本正文。

如果附件已因 compact 退出 SDK 当前链，则不承诺继续展示或下载；前端不得通过原始 JSONL 旁路恢复。

## 7. 预览与下载

### 图片预览

```text
点击图片附件 Chip
  → 请求附件内容接口（inline）
  → 后端验证当前链和 block
  → 返回受控图片 MIME 的二进制
  → 显示大图
```

### 文件下载

```text
点击下载
  → 请求附件内容接口（download）
  → 后端验证授权、当前链和 block
  → Base64 严格解码或文本 UTF-8 编码
  → 以安全文件名返回 attachment 响应
```

PDF、文本及其他文件没有预览入口。

## 8. 发送可用性矩阵

| 草稿状态 | 发送按钮 |
|---|---|
| 无文本、无附件 | 禁用 |
| 有文本、无附件 | 启用 |
| 无文本、附件全部 uploaded | 启用 |
| 有文本、附件全部 uploaded | 启用 |
| 任一 queued/uploading/retrying | 禁用 |
| 任一 failed | 禁用，提示重试或移除 |
| 消息正在提交 | 禁用，防止重复提交 |
