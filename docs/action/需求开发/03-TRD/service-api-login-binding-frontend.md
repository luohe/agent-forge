# Service API 登录态绑定 — 前端 TRD

> 状态: 已完成 | 日期: 2026-11-01

M2 前端已落地(commit `3ccd0108`,34 文件):Modal 组件/eligibility 列表/badge/捕获对话框 + service client + 23 locale;vitest 41/41、eslint rc=0、tsc rc=0;验收见 [08-测试验收/service-api-login-binding](../08-测试验收/service-api-login-binding.md)。

## 关联文档

- 需求来源: [service-api-login-binding](../01-需求池/service-api-login-binding.md)
- PRD: [service-api-login-binding](../02-PRD/service-api-login-binding.md)
- 决策记录: [service-api-login-binding-decisions](../10-决策记录/service-api-login-binding-decisions.md)
- 后端 TRD: [service-api-login-binding-backend](./service-api-login-binding-backend.md)(API surface 以它 §6 为准)
- 接口与数据契约: [service-api-login-binding](../05-接口与数据契约/service-api-login-binding.md)(wire 形态以此为准,含 epoch int 时间字段)
- 交互与流程: [service-api-login-binding](../06-交互与流程/service-api-login-binding.md)

本文档覆盖 `web/` 侧 M2 改造。M1 无前端改动。

## 概述

在 Agent 详情 access 页的 `ServiceApiAccessCard` 上新增「登录态管理」入口,管理 `scope='service_api'` 的绑定(列表/授权/调整过期/撤销/badge)。**trigger 面板(`web/app/components/app/overview/trigger-login-binding/`)零改动**——后端以 `trigger_id` 回填保证其响应契约不变。

## 模块结构

| 路径 | 动作 | 说明 |
|---|---|---|
| `web/features/agent-v2/agent-detail/access/components/service-api-access-card.tsx` | 修改 | 卡片操作区加「登录态管理」按钮 |
| `web/features/agent-v2/agent-detail/access/components/offline-login-binding-modal/` | 新增 | Modal 组件树(范式平移 `AgentApiKeyModal`) |
| `web/service/offline-login-bindings.ts` | 新增 | ky REST 层(范式平移 `web/service/trigger-login-bindings.ts`) |
| `web/app/components/app/overview/trigger-login-binding/` | 不动 | 契约经响应回填保持 |

## 核心设计

- **数据**:REST 层返回行带 `scope_type/scope_id`;本 Modal 只渲染 `scope_type='service_api'` 行(后端已过滤,前端仍防御)。badge 四色阈值与 `trigger-login-binding/types.ts` 同款,前端 `effective_expires_at - now` 定时倒数。
- **授权交互**:eligibility 清单行级「授权」按钮;forward 类立即提交(后端从请求头取 cookie);exchange 类按钮 loading(目标站调用 5-10s);重捕获走 preview → confirm 两阶段(与 trigger 面板同交互)。
- **状态流**:列表加载 → 行操作(授权/调整过期/撤销)→ 乐观更新 + 失败回滚 toast;过期/撤销行主操作变「重新授权」。

## 修改清单

| 文件 | 变更 | 原因 |
|---|---|---|
| `service-api-access-card.tsx` | +按钮 | 入口 |
| `offline-login-binding-modal/*` | 新增 | 管理面 |
| `web/service/offline-login-bindings.ts` | 新增 | API 访问层 |

## 验证方式

- `web/` typecheck + 相关组件单测(若目录有既有测试范式则随范式);
- 手测清单(M2 完成时):开 Modal → 授权 forward/exchange → badge 倒数 → 撤销 → 重新授权;trigger 面板回归无感。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 与 trigger 面板组件复制两份长期漂移 | 中 | 本期有意复制(决策 8:UX 合一不做);share 候选在后续 UX 需求评估 |
