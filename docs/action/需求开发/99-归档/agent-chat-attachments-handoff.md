# Agent 聊天附件需求交接

> 状态: 已归档 | 日期: 2026-09-15 | 用途: 新 Session 实施交接

## 关联文档

- 需求来源: [agent-chat-attachments](../01-需求池/agent-chat-attachments.md)
- PRD: [agent-chat-attachments](../02-PRD/agent-chat-attachments.md)
- TRD: [后端](../03-TRD/agent-chat-attachments-backend.md) / [前端](../03-TRD/agent-chat-attachments-frontend.md)
- 接口契约: [agent-chat-attachments-api](../05-接口与数据契约/agent-chat-attachments-api.md)
- 交互流程: [agent-chat-attachments](../06-交互与流程/agent-chat-attachments.md)
- 测试验收: [agent-chat-attachments](../08-测试验收/agent-chat-attachments.md)
- 决策记录: [agent-chat-attachments-decisions](../10-决策记录/agent-chat-attachments-decisions.md)

## 1. 需求定义

为 AgentForge Preview 和 Published 聊天增加图片、PDF、UTF-8 文本/代码文件的直接上传能力。

核心定义：

> 附件是 Claude 用户消息的一部分，不是平台长期管理的独立文件资产。

临时文件上传成功后，由 Claude Adapter 转换为用户消息 content blocks，Claude transcript 是正式附件的事实来源。

## 2. 已确认边界

- 不讨论或复用 `@Workspace`，附件不复制到 Workspace。
- 不建立长期附件表或消息附件关系表。
- 不引入 PostgreSQL SessionStore。
- 历史严格复用 Claude Agent SDK 当前链，不扫描 JSONL 补回 compact 前或分支上的附件。
- 图片支持真实大图和下载；PDF、文本仅显示文件名并下载，不在线预览。
- Published 授权边界为 `tenant + app + runtime_role`；同 App、同 runtime role 不做 Session 级附件授权隔离。
- Session 只用于消息关联、来源追踪和 transcript 定位。
- 上传期间不生成 pending 消息，不建立后续消息队列，上传完成后不自动发送。

## 3. 最终交互链路

```text
选择或拖入文件
  → 加入当前 Composer 草稿
  → 每个文件独立上传（最多并发 3 个）
  → 分别取得 upload_id
  → 上传中或失败时禁用发送
  → 全部 ready 后用户主动点击发送
  → 提交 text + upload_ids
  → 后端原子 claim 全部 upload
  → RuntimeUserInput
  → Claude Adapter 构造 content blocks
  → Claude transcript 持久化
  → 成功后 consume 并清理临时文件
```

失败附件必须重试或移除后才能发送。每条消息最多 5 个附件。

## 4. Claude 与 SDK 已验证事实

Claude Code VS Code 扩展 2.1.270 使用 `FileReader.readAsDataURL(file)`：

- 图片转 `image/base64`。
- PDF 转 `document/base64`。
- 文本转 `document/text`。
- 普通直接上传不复制到 Workspace。

Claude Agent SDK 0.2.152 的 `ClaudeSDKClient.query()` 支持 `str | AsyncIterable[dict]`。当前 AgentForge 仅调用 `await self._client.query(text)`，目标实现需使用 raw async iterable user envelope。

真实 transcript 结构：

```json
{"type":"image","source":{"type":"base64","media_type":"image/png","data":"<base64>"}}
```

```json
{"type":"document","source":{"type":"base64","media_type":"application/pdf","data":"<base64>"},"title":"原文件名.pdf"}
```

```json
{"type":"document","source":{"type":"text","media_type":"text/plain","data":"<UTF-8 文本>"},"title":"error.log"}
```

PDF 结构已经由本机真实约 5.66 MiB PDF 样本验证，block 顺序为 `document → text`。不要在后续输出附件正文或 Base64。

`get_session_messages()` 返回的 `SessionMessage.message` 是原始 Anthropic message dict，但只覆盖 SDK 当前链。已实证：compact 后 PDF 原始 block 仍在 JSONL，却不再出现在 SDK 当前链。因此当前链外附件不保证预览或下载。

## 5. 消息 UUID 与历史定位

Phase 0 后修订契约：

```text
client_message_id != user_message_uuid
```

浏览器发送前生成 UUID v4 作为请求幂等和乐观关联 ID；Claude raw user envelope 不指定 UUID。SDK 生成真实 `user_message_uuid`，Runner 在本轮 Result 后从当前链解析并通过完成事件/SSE 回传映射。

附件定位固定为：

```text
session_id + SessionMessage.uuid + block_index
```

`block_index` 是原始 `message.content` 数组索引，不是附件数组索引。不得依赖用户消息 `message.id`，也不得扫描 JSONL 后采用首个 UUID 命中，本机曾观测到重复 UUID。

SDK 0.2.152 contract probe 的最终结论：

- raw user envelope 的调用方 UUID只出现在首次 `get_session_messages()`，resume 后不再位于 SDK 当前链；
- SDK 自行生成的用户消息 UUID 在 resume 后保持稳定；
- image/PDF/text/text block 的 shape 和顺序可进入首次历史；
- 应用主动提交的用户消息不会作为 live `UserMessage` 回显，不能把 live 用户消息事件作为 UUID 或完成证据。

HTTP ACK 仅表示进入 Runner 队列，不表示已经写入 Claude transcript。

## 6. 历史投影规则

- 有序遍历原始 `message.content`。
- 合并普通 text block 为正文。
- image/document 转为轻量附件摘要。
- 历史 DTO 不返回 `source.data`、Base64、PDF 内容或文本正文。
- document 文件名从 `title` 恢复。
- image block 没有原始文件名，刷新后合成为 `<message_uuid>-<block_index>.<受控扩展名>`。
- image block 不保存尺寸，历史 `width/height` 允许为 `null`。
- 历史缺失尺寸时只显示文件名，不为补齐尺寸逐图下载或解码。

图片尺寸在浏览器上传前通过 object URL 和 `naturalWidth/naturalHeight` 获取；服务端上传时再次解析并校验真实尺寸，上传响应返回 width/height。

## 7. UI 规范

上传入口：Composer 左下角 `+` 菜单中的“从计算机上传”，同时支持桌面拖放；`Add context` 不属于本需求。

Composer 和用户消息统一使用紧凑 AttachmentChip：

```text
高度 24px；圆角 6px；左右 padding 6px；内部 gap 4px
类型图标 16px；文件名 12px/16px medium；辅助信息 10px/12px
关闭/重试图标 12px；操作热区 16px；最大宽度 240px
Chip 横纵间距 6px；附件区与正文间距 8px
```

- 多附件 `flex-wrap`，保持选择顺序。
- 长文件名 truncate + tooltip。
- 图片不在 Chip 内铺开缩略图。
- Composer Chip 提供 uploading/ready/failed 状态及取消、移除、重试。
- 正式消息 Chip 位于正文上方，无取消、移除、重试。
- 图片 Chip 点击打开真实大图并可下载。
- PDF、文本 Chip 仅下载。
- 刷新前后保持同一种 Chip 视觉。

## 8. 文件限制和安全校验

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

- 图片：`image/png`、`image/jpeg`、`image/webp`、`image/gif`
- PDF：`application/pdf`
- 文本扩展名：`.txt`、`.md`、`.csv`、`.json`、`.log`、`.py`、`.js`、`.ts`、`.tsx`、`.jsx`、`.yaml`、`.yml`、`.xml`、`.html`、`.css`

服务端不能信任浏览器 MIME，必须结合扩展名、声明 MIME、签名/内容识别。文本严格按 UTF-8 解码，不猜测系统编码。

Base64 编码大小按 `4 × ceil(原始字节数 / 3)` 计算；文本大小按 `len(data.encode("utf-8"))` 计算。

## 9. 临时目录与 Redis 状态机

Runtime Role 隔离目录：

```text
{AGENT_NODE_APPS_ROOT}/{runtime_role}/{app_id}/attachments/tmp/{upload_id}/.part
{AGENT_NODE_APPS_ROOT}/{runtime_role}/{app_id}/attachments/tmp/{upload_id}/payload
```

上传时流式写 `.part`，完成类型、大小、签名、图片尺寸、PDF 页数或 UTF-8 校验后，同目录原子 rename 为 `payload`。

Runner 只读挂载：

```text
{local_data_path}/attachments → /app-data/attachments:ro
```

Redis 逻辑 key：

```text
agent:attachment_upload:{tenant_id}:{app_id}:{runtime_role}:{upload_id}
```

物理 key 必须使用 `serialize_redis_name()` 添加全局前缀。推荐字段：`status`、owner scope、`relative_path`、`original_name`、`media_type`、`size`、`sha256`、`width`、`height`、时间字段、`claim_id`、`claim_until`、`client_message_id`。

状态机：

```text
uploading → ready → claimed → consumed
          ↘ failed
claimed ──SDK 发送失败──→ ready
```

一条消息的所有 upload 必须通过一次 Lua/CAS 原子 claim，同时验证 key、owner scope、状态、重复 ID、附件数量和编码总量；任一失败全部不修改。相同 `client_message_id` 重试需幂等。Redis 不可用时安全关闭。consumed 保留 5～10 分钟 tombstone，Node 周期清理无有效 Redis 记录的孤儿文件。

## 10. 固定接口

Preview：

```http
POST /console/api/agent/{agent_id}/preview/attachments/uploads
POST /console/api/agent/{agent_id}/preview/sessions/{session_id}/messages
GET  /console/api/agent/{agent_id}/preview/sessions/{session_id}
GET  /console/api/agent/{agent_id}/preview/sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content
```

Published：

```http
POST /api/agent/attachments/uploads
POST /api/agent/sessions/{session_id}/messages
GET  /api/agent/sessions/{session_id}
GET  /api/agent/sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content
```

Node：

```http
POST /nodes/apps/{app_id}/roles/{runtime_role}/attachments/uploads
POST /nodes/apps/{app_id}/roles/{runtime_role}/sessions/{session_id}/messages
GET  /nodes/apps/{app_id}/roles/{runtime_role}/sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content
```

Runner：

```http
POST /sessions/{session_id}/messages
GET  /sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content
```

Runner 不提供上传接口。Node 请求必须校验可信 `instance_id + generation`。

旧接口 `POST /console/api/agent/{agent_id}/preview/sessions/files` 上传到 Workspace，本需求不得复用。

## 11. 关键 DTO

发送请求：

```json
{"client_message_id":"uuid-v4","text":"分析这些文件","upload_ids":["upload_xxx"]}
```

ACK：

```json
{"accepted":true,"session_id":"...","client_message_id":"...","user_message_uuid":null,"run_id":null}
```

上传响应包含：`upload_id`、`name`、`media_type`、`size`、可空 `width/height`、`expires_at`。

历史附件摘要包含：`message_uuid`、`block_index`、`kind`、`name`、`media_type`、可空 `size/width/height`、`previewable`、`downloadable`，不得包含内容数据。

## 12. 关键代码位置

前端：

- `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx`
- `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`
- `web/features/agent-v2/agent-detail/configure/components/preview/preview-message-converter.ts`
- `web/features/agent-v2/agent-detail/configure/components/preview/session-transport.ts`
- `web/app/components/base/file-uploader/file-type-icon.tsx`
- `packages/dify-ui/src/combobox/index.tsx`

后端与 Runtime：

- `api/controllers/console/agent/preview_sessions.py`
- `api/controllers/web/agent_sessions.py`
- `api/core/agent_sdk/application/session_runtime/contracts.py`
- `api/core/agent_sdk/application/session_runtime/facade.py`
- `api/core/agent_sdk/application/runner/session_actor.py`
- `api/core/agent_sdk/application/runner/http_surface.py`
- `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`
- `api/core/agent_sdk/node/http_surface.py`
- `api/core/agent_sdk/adapters/docker_app_runtime.py`
- `api/core/agent_sdk/adapters/redis_runtime_state.py`
- `api/core/agent_sdk/adapters/redis_takeover_registry.py`
- `api/services/agent_app_instance_service.py`
- `api/services/agent_session_ownership.py`

涉及 Claude Agent SDK 时，先读 `.claude/source/claude-agent-sdk/python-sdk-index.md`，再按需读取 `docs/action/API文档/python.md`。文档是目标方案，不等同于当前代码事实，实施前必须重新核对代码和测试。

## 13. 当前状态与下一步

当前仅完成需求文档，尚未修改业务代码、生成 OpenAPI、运行代码测试或 E2E。`roadmap.md` 已修改，8 份附件需求文档为新增文件；此前 `git diff --check` 已通过，尚未 commit 或 push。新 Session 应重新运行 `git status --short` 核对，不依赖本交接快照。

尚未创建：

```text
docs/action/需求开发/07-任务拆解与排期/agent-chat-attachments.md
```

建议阶段：

1. Phase 0：SDK 0.2.152 UUID 和 content-block contract probe（实施门禁）。
2. Phase 1：临时上传目录、校验、Redis Adapter、原子 claim 和清理。
3. Phase 2：Preview/Published → Node → Runner 消息链路和 Claude Adapter。
4. Phase 3：SDK 当前链历史投影与附件内容接口。
5. Phase 4：Composer 上传入口、并发、24px Chip、发送门禁和乐观消息。
6. Phase 5：刷新展示、图片大图、下载及 Preview/Published E2E。

任务计划需为每阶段列出修改范围、TDD 测试、验收标准、依赖和独立 commit 边界。计划确认前不要开始编码。

## 14. 持续工作约束

- 始终使用中文。
- 修改文件前读取最近的 scoped `AGENTS.md` / `CLAUDE.md`。
- 核对、审计、验证类任务只做只读验证。
- 不输出附件正文、Base64、凭据、token 或 cookie。
- 不使用 `gen-trd` skill。
- 每次最多并发 3 个子 agent，显式使用 Sonnet，并禁止子 agent 调用 Agent、Workflow 或继续派生。
- 每个实施阶段验收后使用 `git commit -n` 独立提交，不 push。
- commit 信息末尾添加 `Co-Authored-By: Claude Code <noreply@anthropic.com>`。

## 15. 新 Session 起始任务

> 请先只读检查当前 Git 状态、需求开发目录规范、附件需求文档、Claude Agent SDK 轻量索引和相关业务代码，不要修改业务代码。然后创建 `07-任务拆解与排期/agent-chat-attachments.md`，把 SDK 0.2.152 UUID contract probe 作为 Phase 0 门禁，并按临时上传、消息链路、历史内容接口、前端 Composer、刷新展示和 E2E 分阶段。每阶段列出修改范围、TDD 测试、验收标准、依赖和独立 commit 边界。不要开始编码，先提交计划供确认。
