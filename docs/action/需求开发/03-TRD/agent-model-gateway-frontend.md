# Agent 多模型统一网关 — 前端 TRD

> 状态: 草稿 | 日期: 2026-09-17

## 关联文档

- PRD: [Agent 多模型统一网关](../02-PRD/agent-model-gateway.md)
- 架构设计: [Agent 多模型统一网关架构](../04-架构设计/agent-model-gateway-architecture.md)
- 后端 TRD: [模型网关后端](./agent-model-gateway-backend.md)
- 接口契约: [Agent 多模型统一网关 API](../05-接口与数据契约/agent-model-gateway-api.md)

## 概述

前端复用现有 Model Provider 管理页与 Agent ModelSelector，只增加 Runtime 兼容性、逻辑模型状态和明确错误反馈，不在浏览器处理 Gateway token 或 Provider 凭据。

## 产品界面

### Model Provider 页面

在已有 Provider/Model 项上展示：

- 可用于 Claude Agent SDK；
- 可用于 Codex；
-兼容等级：Full/Standard/Basic/Unsupported；
-验证版本和最近验证时间；
-配置投影状态；
-不可用原因。

Provider 配置、凭据创建/切换/删除仍沿用现有界面。

### Agent 模型选择器

- 根据当前 Agent Runtime 过滤模型。
- 默认只展示达到生产门禁的模型。
- Preview 可在明确警告下选择实验组合；Published 不允许绕过门禁。
- 不展示 LiteLLM deployment、Provider credential ID 或 endpoint。
- Claude 与 Codex 使用不同能力说明，不假定参数完全一致。

### 错误反馈

至少展示：

- 模型不兼容；
-模型未授权；
- Provider 凭据失效；
-配置尚未投影；
-网关不可用；
-预算或限流；
-模型已禁用或卸载。

不得展示上游 secret、内部 URL 或原始管理错误正文。

## 状态与 API

- 使用生成的 Console Query/Client 调用模型兼容性和逻辑模型 API。
- query key 至少包含 tenant scope、runtime type 和环境门禁。
- Provider credential mutation 成功后只刷新对应 Provider、投影和兼容状态。
- 不在浏览器获取或缓存 Runtime token；Token 仅由控制面下发给受信运行链。

## 修改范围

| 区域 | 变更 |
|---|---|
| Model Provider 页面 | 增加 Runtime compatibility 和 projection status |
| Agent ModelSelector | 按 runtime/compatibility 过滤，显示实验状态 |
| 发布校验 UI | 显示阻塞原因并链接 Provider 配置 |
| 类型/API hooks | 使用生成契约，不新增手写并行客户端 |

## 非目标

- 不提供 LiteLLM admin UI 镜像。
- 不允许用户配置任意 Gateway URL。
- 不在前端生成、展示或复制 Runtime token。
- 不在本需求重做 Provider 凭据表单。

## 验证方式

- 不同 Runtime 得到不同候选模型集合。
- Published 无法选择未达门禁模型。
- Provider 凭据切换后状态正确刷新。
- 所有错误文案不包含 secret 或内部 endpoint。
- 现有 Provider 安装、配置、默认模型和搜索行为无回归。
