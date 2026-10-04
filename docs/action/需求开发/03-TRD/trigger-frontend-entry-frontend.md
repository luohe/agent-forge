# 触发前端入口 — 前端 TRD

> 状态: 草稿 | 日期: 2026-10-04

## 关联文档

- PRD: [schedule-trigger-agent](../02-PRD/schedule-trigger-agent.md)、[webhook-trigger-agent](../02-PRD/webhook-trigger-agent.md)
- 决策记录: [trigger-frontend-entry-decisions](../10-决策记录/trigger-frontend-entry-decisions.md)
- 接口契约: [trigger-frontend-entry](../05-接口与数据契约/trigger-frontend-entry.md)
- 后端 TRD: [schedule-trigger-agent-backend](./schedule-trigger-agent-backend.md)、[webhook-trigger-agent-backend](./webhook-trigger-agent-backend.md)

---

## 概述

补齐 agent 概览页触发源的配置 UI：把 `trigger-card.tsx` 从「仅列表 + 启停」扩展为「列表 + 创建 + 启停 + webhook URL 展示」。契约随 `AppTrigger` 去 `node_id` 重建，普通化的 REST helper 迁到生成式 `consoleQuery` / `consoleClient`。

## 模块结构

| 文件 | 类型 | 职责 |
|---|---|---|
| `web/service/use-tools.ts` | 修改 | `AppTrigger` 类型去 `node_id`；`useUpdateTriggerStatus` 改调生成式 client；新增 `useCreateSchedule` / `useCreateWebhook` |
| `web/service/apps.ts` | 修改 | 死代码 `fetchWebhookUrl` 删除或替换为指向新 console 接口 |
| `web/app/components/app/overview/trigger-card.tsx` | 修改 | status key 从 `node_id` 改 `id`；补创建 schedule / 生成 webhook URL UI |
| `web/app/components/workflow-shared/store/trigger-status.ts` | 核对 | Zustand status map key 语义（`node_id` → `id`） |
| `web/i18n/*/` | 修改 | 新增创建 schedule / webhook URL 展示文案 key（同步所有 locale） |

## 核心设计

### 契约对齐

```ts
// before
type AppTrigger = { id; trigger_type; title; node_id: string; provider_name; icon; status; created_at; updated_at }

// after —— 去 node_id；webhook 触发源带 url，schedule 触发源带计划字段
type AppTrigger = {
  id: string
  trigger_type: 'trigger-webhook' | 'trigger-schedule' | 'trigger-plugin'
  title: string
  provider_name: string
  icon: string
  status: 'enabled' | 'disabled'
  // webhook 触发源
  webhook_url?: string
  webhook_debug_url?: string
  // schedule 触发源
  cron_expression?: string
  timezone?: string
  next_run_at?: string | null
  created_at: string
  updated_at: string
}
```

- `status` 前缀只暴露二态：后端 `rate_limited` / `unauthorized` 归为 `disabled`（决策 6）。
- status key：Zustand `useTriggerStatusStore` 的 map key 从 `trigger.node_id` 改为 `trigger.id`。

### 数据流

```
useAppTriggers(appId)  →  consoleQuery GET /apps/{appId}/triggers
  → useCreateWebhook() →  POST /apps/{appId}/triggers/webhook → 展示 webhook_url
  → useCreateSchedule() →  POST /apps/{appId}/triggers/schedule
  → invalidateAppTriggers(appId)
启停：useUpdateTriggerStatus({appId, triggerId, enableTrigger})
  → POST /apps/{appId}/trigger-enable
```

### UI 交互

- `trigger-card.tsx` 保留现有列表 + 开关，改为 `trigger.id` 作 key。
- 新增「添加触发源」入口：
  - schedule：创建/编辑表单（可视化频率 或 手动 cron + 时区），前端把可视化转 cron 后下发。
  - webhook：点击生成 → 展示/复制 `webhook_url`。
- 交互形态（独立 modal 或卡片内联面板）由实现阶段按 `how-to-write-component` skill 落地。

## 修改清单

| 文件 | 变更 | 原因 |
|---|---|---|
| `use-tools.ts` | `AppTrigger` 去 `node_id`；新增创建 hooks | 决策 1/2 |
| `apps.ts` | 删/替换 `fetchWebhookUrl` | 决策 4 死代码替换 |
| `trigger-card.tsx` | status key 改 `id`；补创建/URL UI | 决策 2 |
| `trigger-status.ts` | key 语义核对 | 决策 1 |
| `i18n/*/` | 新文案 key | 用户可见文案 |

## 配置变更

无（纯前端；生成式 client 沿用既有 transport token/CSRF 策略）。

## 验证方式

- typecheck：`AppTrigger` 无 `node_id`、`webhook_url` 可选字段类型正确、status key 改 `id` 编译通过。
- vitest：`trigger-card` 渲染 schedule/webhook 触发源、启停交互命中 `/trigger-enable`、创建/URL 展示正常路径。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| `AppTrigger` 去 `node_id` 的协议变更 | 前端 else 引用 `node_id` 编译失败 | 契约对齐 + typecheck 全覆盖 |
| `generate_webhook_trigger_endpoint` stub 返回空串 | webhook_url 展示为空 | 后端回退 `webhook_id` 展示；绝对 URL 待端点 owner（记录已知限制） |
| 交互形态未定 | UI 返工 | 范围已定（列表+创建+启停+URL）；具体形态按 skill 落地 |