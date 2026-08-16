# Preview 代码基线对账

> 日期: 2026-08-16

## 结论

PRD 对消息主链路、Claude CLI Adapter、SSE 主事件和租户 owner-chain 的描述基本正确，但需要严格区分“当前 CLI Preview 已有行为”与“SDK MVP 新增验收要求”。

## 差距与处理

1. **入口模式**：非 Community 环境默认进入 Build，Preview 是 Configure 页面中的 `mode=preview` 切换入口；Build 与 Preview 共用 chat API。PRD 应明确验收对象是 Preview 模式，而不是泛指 Configure 默认入口。
2. **发送前保存**：当前逻辑只在 draft dirty 或模型发生有效变化时执行实际保存；clean draft 为 no-op。产品要求应表述为“确保最新配置已持久化”，而不是要求每次发送都产生保存请求。
3. **状态持久化**：当前成功路径未显式写入完成状态；失败路径保存部分文本和 ERROR，但历史展示未消费 status/error。PRD 中完成/失败状态持久化及失败部分文本刷新展示属于 SDK MVP 新增要求，不是既有基线。
4. **刷新恢复**：Preview conversation ID 当前仅存于前端内存，页面刷新后不会自动恢复之前会话。PRD 中刷新后读取最终回答和状态属于新增产品要求，需要会话定位与失败状态展示支持。
5. **E2E 缺口**：当前浏览器 E2E 未直接覆盖 Preview 模式的发送、文本增长、成功/错误终止、失败部分文本、刷新恢复和双租户隔离。SDK MVP 必须补充可执行验收证据。

## 对账原则

- 迁移前基线：Preview 模式可发送真实文本请求、消费文本/结束/错误事件，并通过现有 Web—任务通道—Worker—CLI 链路运行。
- MVP 新增要求：显式完成/失败状态、失败部分文本的一致持久化、刷新后定位并读取结果、完整 Preview 端到端验收。
