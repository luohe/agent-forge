# Product Brief 输入对账

> 日期: 2026-08-16

## 结论

PRD 与 Addendum 已覆盖 Product Brief 的核心目标、SDK-only 原则、文本优先范围、Preview 完整链路验收、租户隔离和历史数据边界。以下差距需要在定稿前修正或明确延期。

## 差距与处理

1. **Debug 与 Preview**：首个 MVP 只验收 Configure 页面 `mode=preview` 的 Preview 模式；不把 Build/Debug 模式纳入同一验收范围。两者即使共用 API，也不能据此视为产品行为等价。
2. **入口扩展准入**：扩展到 Console 正式对话和 Service API 前，必须先通过文本 MVP 全部发布门槛，并为新增入口分别完成身份边界、事件契约、持久化和端到端验收。
3. **SSE 字段与错误文案**：PRD 已定义产品语义，精确稳定字段和错误码属于接口契约；用户可见错误文案需在 PRD 中给出类别级要求，具体文案在交互/接口文档落实。
4. **后续阶段顺序**：Addendum 应保持多轮会话 → 停止/超时/失败 → 工具 → 后台恢复 → 生产治理 → 遗留清理 → 入口扩展的顺序。
5. **Runtime 所有权边界**：Runtime 与 Web 后端、Redis、数据库的所有权和服务协议属于 TRD/架构设计阻塞项，应在 Addendum 中明确保留。
