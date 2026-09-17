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

- 模型选择组件同时提交 `plugin_id`、`model_provider`、`model` 和 `credential_ref {type,id,provider}`。
- 不显示或回传密钥明文；凭据列表只展示名称、类型和可用状态。
- 已选择凭据被删除或不可达时显示失效状态，不自动切换租户默认凭据。
- 修改 provider/model 时清空不兼容的 ref，要求用户重新选择。
- 修改 credential_ref 后显示“保存后将重建运行实例/使当前会话中断”的明确提示。

## 旧 Snapshot 体验

旧配置含模型但无显式 ref 时：

1. 页面正常打开并保留模型信息；
2. 凭据字段显示“需要重新选择”；
3. 保存和发布按钮进入阻断态并说明原因；
4. 用户选择有效凭据后才允许保存；
5. 保存创建新 snapshot，不改写历史 snapshot。

## 发布体验

发布前沿用后端权威校验。前端预检缺失 ref 以减少失败，但不得取代后端门禁。后端返回 ref missing、provider mismatch、credential unavailable 时映射为模型配置区错误，不显示内部表名、ref 原值或 secret 细节。

## P0 Provider 范围

界面仅把官方 Anthropic 标为 Agent Runtime 可用。其他 Provider 和 Codex 不应出现“已兼容”承诺；可显示“后续支持”但不可提交到 P0 Published。

## API 依赖

继续复用 composer save/publish 与模型凭据枚举 API；运行聊天仍走现有 Preview/Published Session API。浏览器不得访问 internal listener 地址。

## 验证状态

后端 `credential_ref` 门禁已有实现事实；本轮未完成前端真实交互验收。需补组件测试与浏览器 E2E：旧配置阻断、ref 切换、凭据删除、provider 切换、发布错误定位。故本文保持“草稿”。
