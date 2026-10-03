> 状态: 新建 | 严重度: 中 | 日期: 2026-10-03

# SDK 原始消息与翻译层没有对账，关键字段是否丢失尚未核对

## 关联

- 发现于: 会话实时思考与 `info` 透出。上游契约 [session-contract §3.4](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)、[历史投影](../05-接口与数据契约/agent-session-history-projection.md)
- SDK 类型: `docs/action/API文档/python.md` 的 `Message`、`SessionMessage`、`ContentBlock`（约 1461、279、1814 行）
- 代码位置:
  - 翻译入口: `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:352-386`
  - 实时流只取正文和思考增量: 同文件 `:423-451`、`:528-539`
  - 实时不再把完整 `AssistantMessage` 收成一份官方 `info`。历史 `info` 仍走 `_redact_sdk_payload`
  - 历史 `info` 整份带出后按键删除: 同文件 `:1084-1111`
  - 中性消息定义: `api/core/agent_sdk/application/runner/sdk_runtime_port.py:31-130`

## 现象

实时消息先经过 `SdkMessageTranslator`，再变成 SSE。历史消息先读 SDK `SessionMessage`，再经 `_redact_sdk_payload` 写入 `info`。两条路都没有和 SDK 原始对象做字段对账。

目前只能确认「页面上要显示的思考正文、答复正文、工具、回合结束」有对应事件。SDK 上其余字段是留下、故意去掉，还是漏掉，没有一份对照表。

## 根因（部分已确认，对账结论待核实）

翻译层故意把 SDK 类型挡在适配器内，执行器和浏览器只认 `SdkMessage`。这个边界本身不是缺陷。缺陷是去掉字段时没有对照 SDK 原始消息核对，哪些是产品不需要的，哪些是还要给用户或后续链路用的。

已确认会从实时或 `info` 中去掉、但是否关键仍待判定：

- 思考 `signature` 与 `signature_delta`。当前不回放给模型，浏览器也不显示。
- 实时流里除 `text_delta`、`thinking_delta` 以外的事件，包括工具参数逐字增量、内容块起止、`message_delta`。
- 已经逐字发送过的答复正文，不再从完整 `AssistantMessage` 追加一次。
- 完整 `AssistantMessage` 里的思考正文不进入实时流。实时思考只来自 `thinking_delta`；刷新后从历史 `info` 读取。
- 单条 `AssistantMessage` 的 `error`、`usage`、`stop_reason` 不进实时事件。整回合用量和停止原因在 `ResultMessage` 的 metadata 里。
- `MirrorErrorMessage` 转成系统通知时 `data` 为空（`:419-420`）。
- 实时用户消息只转发 `tool_result`，不回放用户正文。
- 历史 `info` 去掉任意键名 `signature`，以及图片、文档块的 `source`。附件摘要在 `info` 外面。

## 影响面

预览和已发布会话共用这条翻译。实时思考只保留增量；刷新后的思考从历史 `info` 读取。漏掉的如果是展示或子代理归属字段，用户看到的会话会缺一块。不涉及跨租户和凭据。

## 处置

实时完整 `AssistantMessage` 不再另发一份。其余翻译行为先保持。后续用同一条 SDK 原始消息对照翻译结果，逐字段标成「保留 / 故意去掉 / 疑似丢失」。对账至少覆盖 `Message` 各成员、`ContentBlock` 和历史 `SessionMessage`。确认丢失且产品需要的字段再补翻译。
