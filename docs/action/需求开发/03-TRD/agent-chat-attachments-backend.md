# Agent 聊天附件 — 后端 TRD

> 状态: 已完成 | 日期: 2026-09-16

## 关联文档

- PRD: [agent-chat-attachments](../02-PRD/agent-chat-attachments.md)
- 前端 TRD: [agent-chat-attachments-frontend](./agent-chat-attachments-frontend.md)
- 接口契约: [agent-chat-attachments-api](../05-接口与数据契约/agent-chat-attachments-api.md)
- 交互流程: [agent-chat-attachments](../06-交互与流程/agent-chat-attachments.md)
- 测试验收: [agent-chat-attachments](../08-测试验收/agent-chat-attachments.md)
- 决策记录: [agent-chat-attachments-decisions](../10-决策记录/agent-chat-attachments-decisions.md)

## 1. 概述

后端负责临时上传、可信附件解析、Runtime 输入、Claude content block 转换、SDK 当前链历史摘要以及按需内容读取。附件不进入 Workspace，也不建立长期附件数据表。

## 2. 模块边界

```text
Controller
  → TemporaryUpload Use Case / Store Port
  → SessionRuntime Facade
  → RuntimeUserInput
  → Claude Agent SDK Adapter
```

- Controller 只接收文件或 `upload_ids`，不接收服务器路径和可信 metadata。
- 应用层拥有 `RuntimeUserInput` 与附件输入模型。
- 临时存储 Adapter 管理临时文件和 Redis 元数据。
- Claude SDK Adapter 独占 image/document content block 构造。
- Session Reader 只使用 Claude Agent SDK 当前链投影历史。

## 3. 临时上传

临时文件存放在 Runtime Role 隔离的 App 本地目录、Workspace 之外：

```text
{AGENT_NODE_APPS_ROOT}/{runtime_role}/{app_id}/attachments/tmp/{upload_id}/.part
{AGENT_NODE_APPS_ROOT}/{runtime_role}/{app_id}/attachments/tmp/{upload_id}/payload
```

`{local_data_path}/attachments` 以只读方式挂载为 Runner 的 `/app-data/attachments`。上传先流式写入 `.part`，完成大小、MIME、文件签名及图片尺寸/PDF 页数校验后，在同目录原子 rename 为 `payload`。Runner 不提供上传接口，也不能修改或删除该目录。

每个文件独立上传，生成不可预测的 `upload_id`。Redis 逻辑 key 为：

```text
agent:attachment_upload:{tenant_id}:{app_id}:{runtime_role}:{upload_id}
```

物理 key 必须通过 `serialize_redis_name()` 添加全局前缀。Redis 临时记录至少包含：

```text
upload_id
owner_scope: tenant_id + app_id + runtime_role
relative_path
original_name
media_type
size
sha256
width
height
status
created_at
expires_at
claim_id
claim_until
client_message_id
```

临时上传 TTL 固定为 1 小时，单文件上传超时为 5 分钟。状态机为：

```text
uploading → ready → claimed → consumed
          ↘ failed
claimed ──SDK 发送失败──→ ready
```

一条消息中的全部 `upload_ids` 必须通过单次 Redis Lua/CAS 操作原子 claim：校验所有 key、完整 owner scope、状态、重复 ID、数量和编码总量后一次性从 `ready` 转为 `claimed`；任一失败则全部不修改。相同 `client_message_id` 对已有 claim 幂等。Redis 不可用时安全关闭，不能跳过附件继续发送。

SDK 接受完整用户消息后转为 `consumed`，删除临时文件，并保留 5～10 分钟 tombstone 防止重复消费；SDK 发送失败时回到 `ready`。清理失败不得把已成功的 Claude 消息回滚为失败，应记录告警。Redis TTL 不能删除磁盘文件，因此 Node 需周期清理无 Redis 记录的孤儿 `.part` 和 `payload`。

## 4. Runtime 输入与 Adapter

当前 `send(text: str)` 收敛为接收应用层输入模型。浏览器生成 UUID v4 仅作为 `client_message_id`（请求幂等和乐观消息关联）；Claude raw user envelope 不再指定顶层 `uuid`，由 SDK 生成可在 resume 当前链稳定保留的真实用户消息 UUID：

```python
RuntimeUserInput(
    client_message_id="<client UUID v4>",
    text="分析这些文件",
    attachments=[...],
)
```

Runner 在本轮 Result 后读取 SDK 当前链，按本轮新增用户消息解析 `user_message_uuid`，并通过内部完成事件/SSE 回传 `client_message_id → user_message_uuid` 映射。

Adapter 按可信 MIME 和服务端读取结果构造：

- 图片：`image` + `source.type=base64`。
- PDF：`document` + `source.type=base64` + `title`。
- 文本：UTF-8 解码后构造 `document` + `source.type=text` + `title`。
- 文本 block 与附件 block 的顺序由接口契约固定并通过 contract probe 验证。

Python SDK 未提供可在应用层依赖的统一强类型输入 block，因此 raw wire shape 只能存在于 Claude Adapter 内。SDK 0.2.152 contract probe 证明：调用方指定 UUID 虽出现在首次历史，但 resume 后不再位于 SDK 当前链；SDK 自行生成的用户 UUID 才能跨 resume 稳定保留。应用主动提交的用户消息也不会作为 live `UserMessage` 回显，因此 Adapter 不指定 UUID，Runner 在 Result 后从当前链解析真实 UUID。

## 5. 历史投影

使用 `get_session_messages()` 返回的 `SessionMessage.message`：

1. 有序遍历用户消息 `content` 数组。
2. 合并普通 text block 为正文。
3. 将 image/document 映射为附件摘要，保留原始 `block_index`。
4. 不把 `source.data` 复制到公开 DTO。
5. 继续保持现有 tool_result 投影行为。

附件定位使用：

```text
session_id + SessionMessage.uuid + block_index
```

不能使用 assistant `message.id` 代替用户消息顶层 UUID，也不能扫描 JSONL 后按第一个 UUID 命中。

### 文件名和大小

- 图片无原始文件名：按消息 UUID、block index 和受控 MIME 映射合成名称。
- document 优先使用清洗后的 `title`。
- Base64 大小按严格解码字节数计算；摘要阶段可按编码长度和 padding 精确推导。
- text document 大小为 `len(data.encode("utf-8"))`。
- Claude image block 不保存 `width`/`height`。新上传图片在上传校验阶段提取显示方向尺寸；历史 block 没有可信尺寸时摘要返回 `null`，不在列表请求中逐图 Base64 解码。

## 6. 内容读取

内容接口每次执行：

1. 校验 Preview 或 Published 身份及 `tenant + app + runtime_role`。
2. 读取指定 Session 的 SDK 当前链。
3. 验证消息 UUID 属于该链。
4. 验证 block index、block 类型、source 类型和 MIME。
5. 对 Base64 严格解码，对 text 使用 UTF-8 编码。
6. 执行响应大小限制并清洗文件名。
7. 图片预览返回 `inline`；所有下载返回 `attachment`。

仅允许受控图片 MIME 内联，禁止 HTML、SVG 等主动内容以内联方式返回。

## 7. 修改范围

主要改动预计涉及：

- Session Runtime 请求契约和 Facade 的附件校验/解析。
- Runner command、SessionActor 和 Runtime Port 的附件透传。
- Claude Agent SDK Runtime Adapter 的 content block 构造。
- Claude SDK Session Reader 的用户附件摘要投影。
- Preview 与 Published 上传、消息和附件内容 Controller。
- Node/Runner 内部上传与内容读取代理。
- Redis 临时上传 Adapter 与过期清理。

实际文件清单必须在实现前结合当前代码重新核对。

## 8. 配置变更

集中配置固定为：

```text
max_attachments_per_message = 5
max_concurrent_uploads = 3
max_image_bytes = 7 MiB
max_image_dimension = 8000 px
max_pdf_bytes = 15 MiB
max_pdf_pages = 100
max_text_bytes = 256 KiB
max_encoded_attachments_bytes = 24 MiB
temporary_upload_ttl = 1 hour
single_upload_timeout = 5 minutes
```

允许类型：

- 图片：`image/png`、`image/jpeg`、`image/webp`、`image/gif`。
- PDF：`application/pdf`。
- UTF-8 文本扩展名：`.txt`、`.md`、`.csv`、`.json`、`.log`、`.py`、`.js`、`.ts`、`.tsx`、`.jsx`、`.yaml`、`.yml`、`.xml`、`.html`、`.css`。

服务端必须结合扩展名、声明 MIME 和文件签名/内容识别，不信任浏览器 MIME。文本必须严格 UTF-8 解码，不猜测系统编码。

编码总量按实际 Claude 输入估算：Base64 文件为 `4 × ceil(bytes / 3)`，文本为 UTF-8 字节数。24 MiB 是附件编码总量上限，不是整个 Claude API 请求体上限；仍需给系统提示、消息正文和协议字段预留空间。

## 9. 验证方式

- 临时上传状态、TTL、归属、并发消费和清理单测。
- RuntimeUserInput 到 Claude block 的 Adapter contract probe。
- 图片、PDF、文本真实 transcript 结构回归样本。
- SDK 当前链历史摘要和 compact 降级测试。
- 内容接口授权、UUID/block 定位、严格 Base64、MIME 和文件名测试。
- Preview/Published 端到端上传、发送、刷新和下载。

## 10. 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 大附件放大 transcript | Session 读取和存储成本升高 | 大小/数量门禁，历史只投影摘要 |
| 上传成功但消息失败 | 临时文件滞留 | TTL、可重试状态和清理任务 |
| compact 移除旧附件 | 旧附件不可下载 | 产品明确当前链能力边界 |
| SDK wire shape 变化 | 附件发送失效 | Adapter 隔离和 contract probe |
| MIME/文件名伪造 | 内容嗅探或响应头风险 | 服务端识别、allowlist、清洗与 nosniff |
