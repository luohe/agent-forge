# Plugin Trigger 复用策略与分叉裁决（ADR）

> 状态: 已确认 | 日期: 2026-10-05

## 背景

plugin 触发源（GitHub / Telegram / Slack 等第三方事件源 → 订阅 → OAuth → Agent Session）是 [trigger-agent-runtime-bridge](../../02-PRD/trigger-agent-runtime-bridge.md) PRD §14 预留的第三类触发源（`AppTriggerType.plugin`）。阶段 B 债务审计对 trigger 执行链的处置是「管理层 preserve、执行层 stub with 退出条件」，结果 plugin 侧「管理面半残、执行层整体抽空」：

- `TriggerManager` / `PluginTriggerProviderController` 为 fail-fast stub
- 13 个领域实体全 `pass`
- 加密/锁工具 stub
- `services/trigger/trigger_service.py` 整文件删除（事件入口 `process_endpoint` 缺失）

但插件运行时、订阅/OAuth 数据表、事件到达入口**完整健在**。本 ADR 记录「怎么复用原 Dify 触发器插件生态」的复用策略与三个需裁决的分叉。

关联需求：[plugin-trigger-agent](../../01-需求池/plugin-trigger-agent.md)、[PRD](../../02-PRD/plugin-trigger-agent.md)

## 决策一：复用策略 = 原样移植 + 单点落点改造（策略 A）

### 备选

- **A. 原样移植 + 单点落点改造**（采纳）：从 `/Users/xiazhiqiang14/o2o/dify-main` 取回被删的 `core/trigger/` 整层 + `services/trigger/trigger_service.py` 原版实现，只把「事件到达 → 触发 workflow run」这一落点换成「事件到达 → `TriggerContext(trigger_type="plugin")` → `SystemTriggeredSessionService.run()`」。其余不换胶水逻辑：与 plugin daemon 通信的 `PluginTriggerClient`（8 个 RPC）、OAuth handler、endpoint 生成、订阅/凭证数据表全部原样复用。
- **B. 自建 provider 适配层**：不找回原 trigger 领域层，自己写一套「事件源 → agent」适配。
- **C. 每触发源独立注册**：GitHub / Telegram / Slack 各自写接入。

### 结论

采 A。

**依据**：
- 90% 的胶水逻辑（plugin daemon 通信、OAuth、endpoint、订阅/凭证）已完整保留，且与 plugin daemon 的 RPC 契约冻结；自建（B/C）要同时复刻这层并在 `PluginTriggerClient` 之外再造一套，纯重复劳动且偏离 dify 插件运行时。
- 唯一真正的「失血点」是那层被删的领域模型 + 事件入口，而这些**有完整源码可回取**（`dify-main`），回取成本远低于重写。
- 落点差异被 `SystemTriggeredSessionService` 封装在单点（`TriggerContext.trigger_type` 扩展一个字面量 + 订阅→agent 组装），不渗入事件解析/分发上游。

**风险**：
- 回取源码可能带进旧 workflow 依赖（`sync_plugin_trigger_relationships` 依赖 `WorkflowPluginTrigger` 与 workflow 节点遍历）——必须按决策三砍掉，不能让旧 node 关系渗回 agent 侧。

## 决策二：一订阅 → 多 agent，复用 `AppTrigger` 承载（砍掉 node 关系）

### 备选

- **A. 复用 `AppTrigger` 承载订阅→agent 关系**（采纳）：`AppTrigger` 已有 `source_id`（指向「拥有源行」的订阅行）+ `provider_name`（plugin 预留）+ `trigger_type=TRIGGER_PLUGIN`。一订阅对应多行 `AppTrigger`（每 agent 一行），`source_id` 指向同一 `TriggerSubscription.id`。无需新表。
- **B. 保留 `WorkflowPluginTrigger` 订阅者关系表**：沿用原表把订阅↔workflow 关系改成订阅↔agent。
- **C. 新建订阅→agent 关系表**。

### 结论

采 A。

**依据**：
- `AppTrigger` 是「触发源 → 应用」的标准承载，schedule / webhook 都已用它。plugin 订阅只需复用同一张表，`source_id` 语义从「源行 id」延伸到「订阅 id」，与既有字段注释（"Optional owning source row id"）天然契合。
- 原 `WorkflowPluginTrigger` 是「workflow 节点 → 插件订阅」的关系，语义与「agent 订阅」不同；保留它等于为已删除的 workflow 引擎保留一条尸表并强行改写语义。砍掉最干净。
- 一订阅→多 agent 的广播语义天然由「多个 `AppTrigger` 行指向同一订阅」表达，符合原 Dify 的「一订阅多订阅者」语义，无需新抽象。

**风险**：
- `AppTrigger.source_id` 需回填对应 `TriggerSubscription` 外键；若原表已有 unique 约束需要核对是否允许多行同 `source_id`（TRD 需确认迁移策略）。

## 决策三：事件变量 + 提示词模板（非裸 JSON 拼串）

### 备选

- **A. 事件变量 + 可编辑提示词模板**（采纳）：事件到达后，把事件 payload 解析成变量字段，用户可编辑一条提示词模板，触发时用事件变量填充模板，组装成 `TriggerContext.text` 喂给 Agent。
- **B. 裸 JSON 拼接**：把事件 payload 直接 `json.dumps` 后作为 `text`（webhook 现状做法）。

### 结论

采 A。

**依据**：
- 裸 JSON（B）是 webhook 前一轮的临时做法，事件字段无结构、用户无法在触发前约定 Agent 该怎么读变量，对第三方事件源（字段各异）体验差。
- 用户明确选了「事件变量 + 提示词模板」。与已落地的 webhook/schedule「拼接进 `text`」语义一致，只是事件侧多了「变量解析 → 模板填充」一步，落点仍在 task 层的 `TriggerContext.text`。
- 模板拼装的精确契约（字段引用语法、模板存哪、兜底文案）交 TRD 定。

**风险**：
- 「事件变量」的 schema 由 provider 的 subscription 声明（provider 侧 subscription schema 声明 event 输入变量），需对齐 provider 的订阅输入定义，避免字段引用与 provider 契约脱节。

## 相关决策（已落地参照）

- [trigger-agent-runtime-bridge](../../02-PRD/trigger-agent-runtime-bridge.md)：三类触发源统一由 `SystemTriggeredSessionService` 分发。
- [schedule-trigger-agent](../../02-PRD/schedule-trigger-agent.md)、[webhook-trigger-agent](../../02-PRD/webhook-trigger-agent.md)：同底座同层的两个已落地触发源，prompt 拼接契约先例。