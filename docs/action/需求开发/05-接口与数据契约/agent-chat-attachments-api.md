# Agent 聊天附件 — 接口与数据契约

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- PRD: [agent-chat-attachments](../02-PRD/agent-chat-attachments.md)
- TRD: [后端](../03-TRD/agent-chat-attachments-backend.md) / [前端](../03-TRD/agent-chat-attachments-frontend.md)
- 交互流程: [agent-chat-attachments](../06-交互与流程/agent-chat-attachments.md)
- 测试验收: [agent-chat-attachments](../08-测试验收/agent-chat-attachments.md)
- 决策记录: [agent-chat-attachments-decisions](../10-决策记录/agent-chat-attachments-decisions.md)

## 1. 契约边界与路由

### Preview

```http
POST /console/api/agent/{agent_id}/preview/attachments/uploads
POST /console/api/agent/{agent_id}/preview/sessions/{session_id}/messages
GET  /console/api/agent/{agent_id}/preview/sessions/{session_id}
GET  /console/api/agent/{agent_id}/preview/sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content
```

### Published

```http
POST /api/agent/attachments/uploads
POST /api/agent/sessions/{session_id}/messages
GET  /api/agent/sessions/{session_id}
GET  /api/agent/sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content
```

### Node Agent

```http
POST /nodes/apps/{app_id}/roles/{runtime_role}/attachments/uploads
POST /nodes/apps/{app_id}/roles/{runtime_role}/sessions/{session_id}/messages
GET  /nodes/apps/{app_id}/roles/{runtime_role}/sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content
```

Node 附件请求必须由控制面附加可信 `instance_id + generation`，不能接受浏览器提供这些字段。

### Runner

```http
POST /sessions/{session_id}/messages
GET  /sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content
```

Runner 不提供上传接口，只从只读挂载读取 Node 校验后的临时附件。旧 Preview `/preview/sessions/files` 上传到 Workspace，与本需求语义冲突，应废弃而非复用。

## 2. 限制参数

```text
单条消息附件数：5
上传并发数：3
图片：原始文件 ≤ 7 MiB，宽高均 ≤ 8000 px
PDF：原始文件 ≤ 15 MiB，页数 ≤ 100
UTF-8 文本：≤ 256 KiB
附件编码后总量：≤ 24 MiB
临时上传 TTL：1 小时
单文件上传超时：5 分钟
```

允许类型：

```text
图片：image/png, image/jpeg, image/webp, image/gif
PDF：application/pdf
文本扩展名：.txt, .md, .csv, .json, .log, .py, .js, .ts, .tsx,
            .jsx, .yaml, .yml, .xml, .html, .css
```

Base64 编码大小按 `4 × ceil(原始字节数 / 3)` 计算，文本按 UTF-8 字节数计算。服务端在上传阶段执行单文件限制，在消息提交阶段再次执行数量和 24 MiB 编码总量限制。

## 3. 临时上传

```http
POST /.../attachments/uploads
Content-Type: multipart/form-data
```

一次请求只包含一个 `file`。

成功响应：

```json
{
  "upload_id": "不可预测随机标识",
  "name": "report.pdf",
  "media_type": "application/pdf",
  "size": 5930829,
  "width": null,
  "height": null,
  "expires_at": 0
}
```

- `name`、`media_type`、`size` 由服务端校验后返回；图片额外返回校验后的显示方向 `width`、`height`，其他类型为 `null`。
- `upload_id` 绑定 `tenant + app + runtime_role`，不能由客户端指定。
- 上传请求超过 5 分钟由客户端终止；服务端也必须设置对应的读取/处理超时。
- 取消上传可中止浏览器请求；已完成临时上传的显式释放接口可在实现阶段按清理需求补充。

## 4. 发送消息

```http
POST /.../sessions/{session_id}/messages
Content-Type: application/json
```

```json
{
  "client_message_id": "uuid-v4，仅用于幂等与乐观关联",
  "text": "分析这个文件",
  "upload_ids": ["upload_xxx"]
}
```

规则：

- 空文本且 `upload_ids` 为空返回 422。
- `client_message_id` 必须是 UUID v4，仅用于请求幂等、claim 关联和前端乐观消息；Claude raw user envelope 不指定顶层 `uuid`，SDK 生成的权威 UUID 统一由 `message.id` 表达。
- `upload_ids` 保持用户选择顺序，不允许重复。
- 服务端验证归属、状态、TTL、数量和大小后，原子构造一次完整 Runtime 输入。
- 任一 upload 无效时整条消息不进入 Claude，不允许部分成功。
- 旧式 `{kind, reference, path, metadata}` 不再作为公开附件提交契约。

ACK 统一返回：

```json
{
  "accepted": true,
  "session_id": "...",
  "client_message_id": "...",
  "run_id": null
}
```

HTTP ACK 仅表示进入 Runner 队列，不表示 transcript 已提交，因此 `run_id` 可为 `null`。真实 `run_id` 仍由 `message_accepted` SSE 返回。`message_accepted.message` 携带可安全渲染的用户消息快照（正文与附件名称、媒体类型、尺寸、预览能力），不包含 `relative_path`、`sha256`、claim 或 upload 标识；本轮 Result 与 UUID correlation 成功后，`message_committed.message` 携带与历史消息 DTO 相同的权威投影，权威 UUID 仅使用 `message.id`：

```json
{
  "event": "message_committed",
  "client_message_id": "...",
  "run_id": "...",
  "message": {
    "id": "SDK UUID",
    "role": "user",
    "content": "分析这个文件",
    "created_at": 0,
    "run_id": null,
    "tool_events": [],
    "attachments": [{ "block_index": 0, "downloadable": true }]
  }
}
```

SSE 不提供持久重放；首次订阅和重连仍通过历史接口 hydrate，并按权威 `message.id`、`client_message_id` 和用户内容回退匹配去重，同时保留尚未进入历史的 optimistic turn。若成功 Result 后的有界 transcript 扫描仍看不到权威投影，本轮不编造 UUID 或附件 block index，也不发送 `message_committed`；`message_end` 结束 sending 状态，随后由历史 hydrate/reconcile 补回权威消息。附件 consume/rollback 独立以真实 SDK Result 经内部 completion endpoint 上报，不依赖 SSE 或 transcript 富化成功。

Claude Agent SDK 0.2.152 contract probe 已证明调用方 UUID 跨 resume 不稳定、SDK 生成 UUID 跨 resume 稳定，且应用主动提交的用户消息不会作为 live `UserMessage` 回显。

## 5. 历史消息 DTO

```json
{
  "id": "用户消息顶层 UUID",
  "role": "user",
  "content": "分析这个文件",
  "created_at": 0,
  "run_id": null,
  "tool_events": [],
  "attachments": [
    {
      "block_index": 0,
      "kind": "image | document",
      "name": "report.pdf",
      "original_name": "report.pdf",
      "media_type": "application/pdf",
      "size": 5930829,
      "width": null,
      "height": null,
      "previewable": false,
      "downloadable": true
    }
  ]
}
```

约束：

- `attachments` 按原始 content block 顺序返回。
- `block_index` 是原始 `message.content` 数组索引，不是附件数组索引。
- 历史 DTO 不包含 `source.data`、Base64、PDF 内容或文本附件正文。
- 图片 `original_name` 为 `null`，`name` 使用受控合成名称。
- 图片 `width`、`height` 为可空显示尺寸：新上传时由服务端校验返回；Claude image block 本身不保存尺寸，历史缺失时返回 `null`，不得为补齐摘要而在列表请求中逐图解码。
- PDF、文本 document 优先从 `title` 恢复名称。

## 6. 附件内容

```http
GET /.../sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content
GET /.../sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content?download=true
```

- 默认仅允许受控图片返回 `Content-Disposition: inline`。
- `download=true` 对所有支持附件返回 `Content-Disposition: attachment`。
- PDF、文本等即使未传 `download=true` 也按 attachment 返回，不提供预览。
- 响应使用附件 MIME、`X-Content-Type-Options: nosniff` 和清洗后的 RFC 5987 文件名。

## 7. 错误语义

| code | HTTP | 含义 |
|---|---:|---|
| `attachment_invalid` | 422 | 类型、编码或文件内容不合法 |
| `attachment_too_large` | 413 | 单文件或响应超过限制 |
| `attachment_limit_exceeded` | 422 | 单消息附件数量超过限制 |
| `upload_not_found` | 404 | upload 不存在、过期或不可见 |
| `upload_not_ready` | 409 | upload 尚未完成或正在消费 |
| `attachment_not_found` | 404 | 消息不在 SDK 当前链或 block 不可访问 |
| `attachment_unsupported` | 415 | MIME 或 block source 不支持 |

越权与资源不存在遵循各 surface 既有资源隐藏语义，不泄露其他 tenant、App 或 Runtime Role 的 upload/附件是否存在。

## 8. Claude block 契约

图片：

```json
{
  "type": "image",
  "source": {
    "type": "base64",
    "media_type": "image/png",
    "data": "<base64>"
  }
}
```

PDF：

```json
{
  "type": "document",
  "source": {
    "type": "base64",
    "media_type": "application/pdf",
    "data": "<base64>"
  },
  "title": "report.pdf"
}
```

文本：

```json
{
  "type": "document",
  "source": {
    "type": "text",
    "media_type": "text/plain",
    "data": "<UTF-8 文本>"
  },
  "title": "notes.txt"
}
```

这些结构由 Claude SDK Adapter 管理，不作为浏览器请求结构。
