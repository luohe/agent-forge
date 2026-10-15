# Plugin 触发器接入 Agent — 前端 TRD

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- PRD: [plugin-trigger-agent](../02-PRD/plugin-trigger-agent.md)
- 需求来源: [plugin-trigger-agent](../01-需求池/plugin-trigger-agent.md)
- 后端 TRD: [plugin-trigger-agent-backend](./plugin-trigger-agent-backend.md)
- 接口与数据契约: [plugin-trigger-agent](../05-接口与数据契约/plugin-trigger-agent.md)
- 任务拆解: [plugin-trigger-agent](../07-任务拆解与排期/plugin-trigger-agent.md)
- 决策记录: [复用策略与分叉裁决](../10-决策记录/plugin-trigger-agent-decisions.md)
- 同层前端 TRD（参照）: [trigger-frontend-entry](./trigger-frontend-entry-frontend.md)（schedule/webhook 已落地）

---

## 概述

在访问点页 `TriggerCard` 补第三个触发源分支 `trigger-plugin`：绑定/订阅/OAuth 配置 UI。绑定交互与 `AppTrigger` 一行 = 一个 agent 绑定对齐（后端把订阅→agent 关系承载在 `AppTrigger`，`source_id`→订阅）。同时解锁当前前端对 provider endpoint 的 dead-stub 规避——后端恢复 provider 层后，`trigger-plugin` 分支可正常拉取 provider 列表。

## 模块结构

| 文件 | 类型 | 职责 |
|---|---|---|
| `web/app/components/app/overview/trigger-card.tsx` | 修改 | 增加 `trigger-plugin` 分支：展示 plugin 触发的 provider 图标 + 订阅绑定 UI |
| `web/app/components/plugins/`（复用） | 复用 | provider 列表/OAuth 配置依托既有 plugin 界面；触发入口路由到 category 'trigger' |
| `web/service/use-tools.ts` | 修改 | `AppTrigger` 类型补 plugin 相关字段（`provider_name` 已存在，加订阅相关可选字段）；新增 `useListTriggerProviders` / 订阅 hooks |
| `web/i18n/*/` | 修改 | plugin 触发源绑定文案 key（同步所有 locale） |

## 核心设计

### 契约对齐

`AppTrigger` 前端类型已有 `trigger_type: 'trigger-plugin'`（见 [trigger-frontend-entry-frontend.md](./trigger-frontend-entry-frontend.md) 契约）。plugin 分支复用该类型，无需新增字段——`provider_name` 承载 provider、`source_id` 承载订阅 id（后端已定不新增 `event_name` 落库）。

**字面量分层**：前端 `trigger_type` 用 `'trigger-plugin'`（`TRIGGER_PLUGIN_NODE_TYPE`，恢复后 = `"trigger-plugin"`），与后端审计落库字面量 `"plugin"`（`AppTriggerType.PLUGIN`，新增）**各司其职、不互相覆盖**。前端只依赖 `'trigger-plugin'` 这一前端字面量，后端枚举/审计字面量由后端 TRD 负责，见 [plugin-trigger-agent-backend.md](./plugin-trigger-agent-backend.md)「字面量分层」。

provider 列表查询：`useListTriggerProviders()` → console 接口（后端恢复 `TriggerManager.list_all_trigger_providers` 后 `GET /workspaces/current/trigger-provider` 不再 500）。当前 [trigger-card.tsx:557-559](../../../web/app/components/app/overview/trigger-card.tsx#L557-L559) 的「只在出现 plugin 类型才查」的规避逻辑，恢复后可改为正常查询。

### 数据流

```
useAppTriggers(appId)  →  trigger 列表
   → 出现 trigger_type === 'trigger-plugin' 时
   → useListTriggerProviders() → provider 列表（画图标）
   → 订阅绑定：选择 provider → 配置订阅/OAuth → 生成 AppTrigger(source_id=订阅, trigger_type=plugin)
   → invalidateAppTriggers(appId)
```

### UI 交互

- `trigger-card.tsx` 现有 switch-case 已含 `case 'trigger-plugin'`（[getTriggerIcon](../../../web/app/components/app/overview/trigger-card.tsx) 第 83 行），分支骨架在。
- 补的交互是：**为 plugin 触发源提供订阅/OAuth 绑定入口**（选择 provider → 授权 OAuth → 绑定到当前 agent），复用 plugin marketplace 已有的 OAuth 授权 + 订阅配置界面（category 'trigger'，`web/app/components/plugins/plugin-routes.ts` 已把 `/integrations/trigger` 路由过去）。
- 提示词模板编辑：plugin 分支每条订阅绑定项提供「提示词模板」多行输入（存后端 `AppTrigger` 侧），字段占位 `{{event.xxx}}`，与 schedule/webhook 的 prompt 分区风格一致。
- 交互形态（modal vs 内联面板）实现阶段按 `how-to-write-component` skill 落地。

## 修改清单

| 文件 | 变更 | 原因 |
|---|---|---|
| `trigger-card.tsx` | 补 `trigger-plugin` 订阅绑定 + provider 列表查询解锁 | PRD 前端绑定入口 |
| `use-tools.ts` | `useListTriggerProviders` + 订阅 hooks | 数据流 |
| `plugin-routes.ts` | 核对 `/integrations/trigger` 路由（复用，不改） | 触发入口 |
| `i18n/*/` | 绑定/OAuth 文案 key | 用户可见文案 |

## 配置变更

无（纯前端；生成式 client 沿用既有 transport token/CSRF 策略）。

## 验证方式

- typecheck：`AppTrigger.plugin` 字段类型、`useListTriggerProviders` 签名、`trigger-card` 分支编译通过。
- vitest：`trigger-card` 渲染 plugin 触发源、provider 列表、订阅绑定 OAuth 正常路径；后端恢复后 `/integrations/trigger` 不再 500。
- 手测：访问点页 `TriggerCard` 出现 plugin 触发源，能选 provider、绑定订阅、触发到 agent。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| `/integrations/trigger` 依赖后端 provider 恢复 | 后端未恢复仍 500 | 前端分支在后端 TRD 落地后启用；当前规避逻辑作为降级 |
| plugin 分支交互形态未定 | UI 返工 | 复用 plugin marketplace 既有 OAuth/订阅界面，不另造 |
| 提示词模板字段占位与 provider schema 脱节 | 变量错位 | 占位语法对齐后端 `{{event.xxx}}` 契约 |