# Agent 详情页可观测面板（日志 + 监控）接入 Claude Agent Runtime

> 状态: 草稿 | 日期: 2026-09-11 | 用途: 需求入口

## 关联文档

- **同源数据架构（必读）**: [agent-session-history](./agent-session-history.md) — 后端不建自建消息表，历史依赖 SDK transcript 投影
- 架构方向: [agent-preview-session-resume](./agent-preview-session-resume.md) — SDK transcript 架构
- 契约生成体系: [contracts-regeneration-fix](./contracts-regeneration-fix.md) — 重新生成契约即删活接口的既有坑
- 姊妹改造（同批，先做）: 详情页 Access 卡接通（WebApp 分享卡 + ServiceApi/api-keys 卡，本条不含，见「范围边界」）
- PRD: 待写 `../02-PRD/agent-detail-observability.md`
- 决策记录: 待写 `../10-决策记录/agent-detail-observability-decisions.md`（数据源 A1/A2 决策）

---

## 卡1 交付后的遗留 follow-up（2026-09-12）

卡1（WebApp 分享卡）已接入新 Claude runtime 并提交（后端 detail 装配 site+maintainer、契约定型、前端类型对齐、access 路由放行）。两处未完成，因触及**独立的 roster 模块契约债**，明确留作后续：

1. **详情页 access 导航 tab 未加**：`navigation.tsx` 的侧边栏本应加一个 access tab（configure 旁），但它渲染 `AgentDetailSidebarActions`，而后者的 prop 类型 `Pick<AgentAppPartial, …>` 引用的 **`AgentAppPartial` 在当前 agent 契约里已不存在**（失效旧类型），导致 `navigation.tsx` 有既有基线 tsc 错误。改 navigation 就必须先修这条链。故卡1 未加导航 tab，**access 页当前仅能通过 URL 直达**（`/agents/{id}/access`，路由已放行、`AgentDetailPage` 的 access 分支已可达）。
2. **roster 模块 `AgentAppPartial` 契约债**：`AgentAppPartial` 失效牵动 7 个文件——`sidebar-actions.tsx` + roster 模块的 `edit-agent-dialog`/`duplicate-agent-dialog`/`agent-roster-list`/`roster/page` 及其测试。它们把 `AgentAppPartial` 用作 dialog prop 类型和 `getQueryData` 泛型。需统一迁移到 `AgentAppDetailResponse`（字段兼容）或新的 partial 类型。**这是独立任务，不属于本 observability 需求，也不属于卡1**；建议单列或并入 [contracts-regeneration-fix](./contracts-regeneration-fix.md)。补上它之后，再回来给详情页加 access 导航 tab。

---

## 一句话需求

Agent 详情页(`/agents/{id}/{section}`)的 **logs（日志）**、**monitoring（监控）** 两个 section，以及 access 页的 **ServiceApi / api-keys 卡（卡2）**，当前都接的是老 Dify agent 时代的数据源/引擎，需要**基于新 Claude Agent SDK runtime 重建数据源与调用入口**后，再对齐前端、放行路由，使其真正可用。

**优先级**：中（第二期可用性；排在同批的卡1 WebApp 分享卡之后）。

---

## 背景：为什么不是"恢复旧代码"

详情页 4 个 section：configure（唯一路由放开）、access、logs、monitoring。后三者前端停留在 8-01（commit `c68ee6a1`），当前 tsc 报错、被 `[section]/page.tsx` 的 `if (section !== 'configure') notFound()` 挡住。

这三张卡的后端曾完整存在于 `be561510^`，8-02 `be561510`（提交信息 "clean up test files" 名不副实）整批删除，9 月重构版 `services/agent_roster_service.py` 只搬回 list/detail/composer/publish/build-draft/copy，**没搬 api-keys/logs/statistics**。

**关键架构鸿沟（本需求的核心）**：旧 `AgentObservabilityService` 读 `models.model.Conversation` / `Message` 聚合算日志和统计——那是**老 Dify agent/workflow 引擎的表**。而新 Claude Agent SDK runtime（`api/core/agent_sdk/`）**不写这些表**：

| | 老 Dify agent（旧后端接的） | 新 Claude Agent SDK runtime（现在实际在跑的） |
|---|---|---|
| 会话消息 | PG `Conversation` / `Message` 表 | 本地 `claude/` transcript 文件（`claude_agent_sdk_runtime.py` `get_session_messages`） |
| token 用量 | Message 表字段 | 只在 SSE `message_end` 事件元数据里飘过，**不落库** |
| session 归属 | — | `PreviewAppScopedSessionOwnership`（非 DB 表） |

所以「把旧 observability_service 恢复回来」= 把 UI 接到一个**新 runtime 永远不写的空表**。logs 永远空、monitoring 永远 0。**恢复代码 ≠ 恢复功能。**

---

## 两个面板要什么（8-01 文案 + 组件坐实）

### logs（日志）
> "记录应用运行状态，包括用户输入、agent 回复、规划和工具调用。"

一张可搜索、可按来源（log source）筛选的运行记录表；点开单条看完整会话轨迹（输入/回复/工具调用明细）。旧接口：`/agent/<id>/logs`、`/logs/<conversation_id>/messages`、`/log-sources`。

### monitoring（监控）
> "追踪 agent 的活跃度、成本和交互质量。"

7 个指标卡：活跃用户、总会话数、总消息数、平均会话交互数、Token 用量、Token 输出速度、用户满意度。旧接口：`/agent/<id>/statistics/summary`（复用 log-sources 做筛选）。

---

## 核心待决策：数据源策略（A1 / A2）

**必须先定，决定后端全部形态。** 建议进 ADR。

- **A1 投影 transcript（读时聚合）**：查询时读 `claude/` transcript 文件 + 汇总 SSE usage。改动小、无迁移；但文件散在各 session workspace，跨 agent 聚合统计难、性能差，session 被清理后数据即丢。
- **A2 落库（写时持久化，倾向推荐）**：在 runtime 事件出口（`message_end` 等）埋点，把 session/message/usage 写入**新的 agent 专属表**（如 `agent_run` / `agent_run_message` / `agent_usage`）。需建 model + 迁移 + runtime 埋点；但从此有稳定、可聚合、可留存的数据源，是长期正确形态。
- **与既有基础设施对齐**：A2 应搭在 Session 持久化链路上（参考 [session_store → PG 降级持久化] 方向），而非复活老 Conversation 表。数据源与 [agent-session-history](./agent-session-history.md) 同为 transcript，可考虑共用投影/落库层。

配套决策：monitoring 7 指标里哪些本期必做（token/会话数/消息数易；"用户满意度"需额外反馈采集，可能本期砍）。

---

## 范围边界

- **在范围**：logs + monitoring 两个 section 的——后端数据源（A1/A2）、`AgentObservabilityService` 等价重写、`/logs`·`/log-sources`·`/statistics/summary` 接口、契约重生成、前端旧类型对齐、`[section]/page.tsx` 路由放行、`navigation.tsx` 导航项。
- **不在范围（同批另做，见姊妹改造）**：
  - **卡1 WebApp 分享卡**：复用 `apps.byAppId.site*` 既有接口，数据后端已齐，纯前端小修——**本批直接做，不进本需求**。
  - **卡2 ServiceApi / api-keys 卡**：**已并入本需求同批处理，本批暂缓做**。详见下节「卡2 归并说明」。
- **不碰**：configure section（另有主线）、preview 实时 SSE 路径。

---

## 卡2 归并说明（api-keys / ServiceApi 卡，2026-09-11 决策）

原以为卡2是「接线级」（`ApiToken` 表在、`BaseApiKeyResource` 基类在、旧 `be561510^` 有完整 `/api-access`·`/api-enable`·`/api-keys` 实现，可直接迁移）。但代码核实发现一个**与卡3同源的语义鸿沟**，故并入本需求、本批暂缓：

- 旧 `_serialize_agent_api_access` 生成的 endpoints 是 `{app.api_base_url}/chat-messages`、`/conversations`、`/messages`、`/parameters` 等——**全是老 Dify app 的 service API 端点**。
- 老 `controllers/service_api/`（`/chat-messages` 等）代码仍在，但**未接新 Claude Agent runtime**（无 `agent_sdk` 引用）；新 runtime 的对外入口是 `web/agent_sessions.py` 的 published-session SSE，**不消费 ApiToken、无 API-Key service 语义**。
- `App.enable_api / api_base_url / api_rpm / api_rph` 字段与 agent detail 的 `enable_api`/`backing_app_id` 仍在，所以卡2**技术上能迁能编译能显示**——但签发的 key 会指向**老 Dify 对话引擎，而非用户配置的 Claude agent**。

**结论**：卡2 不是技术障碍，是产品语义问题（"给用户一个能用的 key，但调错引擎"）。**前置依赖 = 新 Claude Agent runtime 具备等价的 API-Key service 入口**（与卡3的"新 runtime 数据落点"是同一类底座缺口）。在该入口就绪前，卡2 不接通。

**本批（2026-09-11）对卡2的处理**：只做卡1，access 页**临时隐藏 ServiceApi 卡**，不误导用户。

---

## 阻塞 / 前置

- 数据源 A1/A2 决策未定前，不能进入 TRD/接口契约。
- 若走 A2，与 Session 持久化基础设施、[agent-session-history](./agent-session-history.md) 的 transcript 投影层需协同设计，避免两套重复。
- 契约重生成需遵循 [contracts-regeneration-fix](./contracts-regeneration-fix.md) 的既有约束（重新生成会删活接口）。

---

## 排序

同批「详情页接通」三张卡中：卡1（WebApp 分享卡）、卡2（ServiceApi/api-keys）先做（低成本、与 runtime 数据源无关或复用既有表）；**本需求（logs/monitoring）后做**，因需先定数据源策略并可能新建 runtime 埋点与持久化。
