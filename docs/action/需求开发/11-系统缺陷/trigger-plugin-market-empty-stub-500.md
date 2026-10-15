> 状态: 已修复 | 严重度: 中 | 日期: 2026-10-04

# 触发器插件市场被 workflow 引擎移除切成空壳，/workspaces/current/triggers 每次渲染 500

## 关联

- 发现于需求: 触发入口接入 Agent v2 详情页（trigger-agent-runtime-bridge 分支）
- 后续功能线: [plugin-trigger-agent](../01-需求池/plugin-trigger-agent.md)（领域层恢复后，访问点重新查询该接口）
- 发现时代码位置:
  - 空壳定义: `api/core/trigger/trigger_manager.py`（`TriggerManager` 缺 `list_all_trigger_providers`，调用即 `AttributeError`）
  - 500 抛出点: `api/services/trigger/trigger_provider_service.py`（`TriggerManager.list_all_trigger_providers(tenant_id)`）
  - 前端无条件请求: `web/service/use-triggers.ts`（`useAllTriggerPlugins`）
  - TriggerCard 挂载: `web/app/components/app/overview/trigger-card.tsx`（`useAllTriggerPlugins()`）
- 修复后代码位置:
  - `api/core/trigger/trigger_manager.py`（`list_all_trigger_providers` 委托 `list_plugin_trigger_providers`）
  - `web/app/components/app/overview/trigger-card.tsx`（`useAllTriggerPlugins(canEditApp)`）

## 现象

刷新 Agent v2 详情页「访问点」时，控制台每次冒出 3~4 条 `Failed to load resource: 500`，
均来自 `GET /console/api/workspaces/current/triggers`。后端日志对应
`AttributeError: type object 'TriggerManager' has no attribute 'list_all_trigger_providers'`。
TanStack Query 对失败请求自动重试 3 次，放大为多条报错；纯控制台噪音，不阻塞 schedule/webhook 主链路。

## 根因（发现时已确认）

发现时，「触发器（Trigger）插件市场」功能在 workflow 引擎移除改造中被一刀切成 fail-fast 空壳：
`api/core/trigger/trigger_manager.py` 的 `TriggerManager` 只剩 `_removed()`（抛 `NotImplementedError`），
原编排 webhook/schedule/plugin 的核心类已删除。但
`api/services/trigger/trigger_provider_service.py:68` 仍保留老调用
`TriggerManager.list_all_trigger_providers(tenant_id)`，类级缺属性直接抛 `AttributeError` → 500。

前端 `TriggerCard` 通过 `useAllTriggerPlugins()` 无条件请求该接口（本意是拿到 plugin provider
列表去画 `trigger-plugin` 类型触发器图标）。但当前 Agent v2 详情页只有 webhook/schedule 两类触发器，
根本用不到 plugin 列表，请求却每次渲染都发出。

「断层」= 插件市场老代码已删、新代码未建，中间调用链悬空。这与 schedule/webhook 是**两个不同功能域**。

## 影响面

- 平台级控制台噪音（每次刷新触发多设备/多租户的 500 日志），无安全/数据风险。
- 不阻塞 schedule/webhook 的增删改查启停（走的是 `/apps/{app_id}/triggers` 另一组路由，已全链路打通）。

## 处置

已修复。`GET /console/api/workspaces/current/triggers` 不再因 `TriggerManager` 缺方法抛 `AttributeError`。

- `36f045b4`（2026-10-04）：`TriggerCard` 先改为仅在已有 `trigger-plugin` 类型时才请求该接口，止住每次渲染的 500。
- `3646da46`（2026-10-05）：恢复 plugin 触发领域层。`TriggerManager.list_all_trigger_providers` 委托 `list_plugin_trigger_providers`，经 plugin daemon 返回当前租户的触发器插件列表。
- `5d573732`（2026-10-06）：访问点在当前用户可编辑该应用时重新查询该接口，用于插件触发器图标和订阅选择器。这是领域层恢复后的正常请求，不再打到空壳。