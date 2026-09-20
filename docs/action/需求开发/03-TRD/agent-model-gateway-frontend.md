# Agent Node 内嵌模型代理 — 前端 TRD

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent Node 内嵌模型代理](../02-PRD/agent-model-gateway.md)
- 数据 TRD: [数据与凭据解析](./agent-model-gateway-data.md)
- 流程: [模型访问与凭据切换流程](../06-交互与流程/agent-model-gateway.md)
- 决策记录: [模型代理决策](../10-决策记录/agent-model-gateway-decisions.md)

## 范围

前端不直接调用 Node 模型 listener，也不接触 Provider secret。其职责是让模型凭据选择成为显式、可保存、可切换、可阻断发布的配置状态，并对旧 snapshot 给出可行动提示。

## 编辑态

- 模型选择组件提交 `plugin_id`、`model_provider`、`model`；若已有明确凭据可同时提交 `credential_ref {type,id,provider}`，但保存契约允许省略并由后端固化当前有效指针。
- 不显示或回传密钥明文；凭据列表只展示名称、类型和可用状态。
- 已选择凭据被删除或不可达时显示失效状态，不自动切换租户默认凭据。
- 修改 provider/model 时清空不兼容的 ref，要求用户重新选择。
- 修改 credential_ref 后显示“保存后将重建运行实例/使当前会话中断”的明确提示。

## 旧 Snapshot 体验

旧配置含模型但无显式 ref 时：

1. 页面正常打开并保留模型信息；
2. 页面提示“保存后将固化当前凭据”；
3. 允许发起保存，由后端解析并固化当前有效凭据；
4. 后端无法解析时才提示用户重新选择并阻断保存/发布；
5. 保存创建新 snapshot，不改写历史 snapshot。

## 发布体验

发布前沿用后端权威校验。前端预检缺失 ref 以减少失败，但不得取代后端门禁。后端返回 ref missing、provider mismatch、credential unavailable 时映射为模型配置区错误，不显示内部表名、ref 原值或 secret 细节。

## Provider 范围

平台模型与 Provider 动态配置决定可保存、发布的范围，内置 capability registry 不是白名单。后端对已有内置 adapter 的 Provider 按其 capability 校验凭据 scope；对尚无内置 adapter 的动态 Provider，按平台当前 `ProviderModel` / `Provider` 指针固化并校验 `credential_ref`，不提前拒绝保存或发布。若运行时仍缺对应 adapter，模型调用阶段返回 `model_provider_unsupported`。

## API 依赖

继续复用 composer save/publish 与模型凭据枚举 API；运行聊天仍走现有 Preview/Published Session API。浏览器不得访问 internal listener 地址。

## 验证状态

后端“保存时固化、Snapshot 必须完整”的 `credential_ref` 门禁已有实现事实；本轮未完成前端真实交互验收。需补组件测试与浏览器 E2E：旧配置阻断、ref 切换、凭据删除、provider 切换、发布错误定位。故本文保持“草稿”。
