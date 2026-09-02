# Agent Console MVP 前端闭环 — 设计压测

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态：已确认 | 日期：2026-08-15 | 执行：主会话（design-pressure-test skill 本会话不可用，按门禁意图在主会话补测））

## 关联文档

- TRD：[agent-console-mvp](./03-TRD-agent-console-mvp.md)
- PRD：[agent-console-mvp](./02-PRD-agent-console-mvp.md)
- 任务拆解：[agent-console-mvp](./07-agent-console-mvp.md)

## 结论摘要

| 端 | 结论 |
|---|---|
| 后端（roster/composer/adapter/worker） | 有条件实现 |
| 前端（路由/状态/adapter 对齐） | 可实现 |
| 契约（OpenAPI/生成合同） | 有条件实现 |

无“不可实现”项。以下 G-n 为压测中被质询并给出结论的关键设计点，B.2 类假设已写入实现计划的 Global Constraints / 对应任务。

---

## G-1：agent-id adapter 方向是否成立，还是应改前端用 app_id

**质询：** TRD 曾倾向前端改用 `/agent-apps/{appId}`。核实后前端 187 个文件与生成合同全量使用 `/agent/{agent_id}/*`。哪个方向改动面更小、越权风险更低？

**结论（可实现）：** 后端新增 `/agent/{agent_id}/*` 控制器，内部解析绑定 App 后复用 `AgentAppService`。

**理由（完整）：**
- 前端 chat/stop/composer/detail/roster 全部用 agent-id 键（`preview/build-chat-request.ts` 发 `agent/${agentId}/chat-messages`；roster 用 `consoleQuery.agent.get`）。
- 改前端会牵动 187 文件 + 让前端持有/缓存 app_id，反而扩大越权面。
- 后端已有 `App.agent_app_binding_with_session`（`api/models/model.py:511-543`）可从 agent 反查 app，adapter 只需 `resolve_runtime_app(tenant, agent_id)` 一层。
- **约束（写入 T3）：** adapter 只在服务端按 `tenant + scope=roster + source=agent_app + status=active + app_id not null` 解析 App，绝不接受客户端传入 app_id/tenant/snapshot。

## G-2：composer 保存激活会不会破坏已实现的创建/运行链

**质询：** 创建段已建 `version=1` 空 snapshot 并设 `active_config_is_published=True`（`app_service.py:625-638`）。保存激活新 snapshot 是否与此冲突？worker 读取路径是否受影响？

**结论（有条件实现）：**
- **B.2 假设 1（写入 Global Constraints）：** 创建段将 `active_config_is_published` 改为 `False`（`app_service.py:638`）。不批量改写历史数据；Console readiness 以 snapshot 内容为准，不依赖该 flag。
- **B.2 假设 2：** 保存走 `SELECT ... FOR UPDATE` 锁 Agent → 建下一 version immutable snapshot → 原子更新 `active_config_snapshot_id` + `active_config_has_model=true`。worker 现有 `Agent.active_config_snapshot_id == payload.config_snapshot_id` 校验（`worker.py:180`）天然拒绝旧 payload，语义保留。
- **B.2 假设 3：** 相同内容保存 no-op，避免版本膨胀。

**理由：** 创建段与保存段都只写 DB、都在事务内，active pointer 切换是单行原子更新；worker 的 owner-chain 校验不变，不需要改 worker 读取逻辑本身（只改 fallback，见 G-4）。

## G-3：readiness gate 放在哪里才 fail-closed

**质询：** 现有 `send_message` 只检查 `active_config_snapshot_id` 存在（`agent_app_service.py:232`），空 snapshot 也能入队。gate 放前端够吗？

**结论（有条件实现）：** 三层，缺一不可。
- 前端：`runtime_ready=false` 禁发（T7）。
- `send_message`（`agent_app_service.py`）：加载 active snapshot 后复验 model provider/model 与非空 system_prompt，未就绪抛 422 `agent_config_not_ready`，不入队（T4）。
- worker（`worker.py:196`）：删除 `claude-sonnet-5` fallback，缺 model/prompt 抛领域错误并发 error event（T4）。
- **B.2 假设（写入 T4）：** 三层都以“active snapshot 实际内容”为判据，不信任 `active_config_has_model` 派生 flag 单独放行。

## G-4：worker fallback 删除会不会让存量 Agent 崩

**质询：** 删除 `claude-sonnet-5` fallback 后，历史上已保存但无模型的 snapshot 会怎样？

**结论（可实现）：** 这正是期望行为。无模型 = 未就绪 = 不该运行。删除 fallback 后，未就绪请求在 `send_message` 层就被 422 拦截（G-3），根本到不了 worker；即便到达，worker fail-closed 发 error event，前端映射为 `failed` 可恢复态，不锁死界面。不存在“存量 Agent 崩”——它们本就不该用默认模型静默跑。

## G-5：方案 A 边界会不会因悬空合同被动扩大

**质询：** 生成合同已声明 versions/sandbox/skills/files/api-keys 等约 40 条路由，前端也在调。只实现 P0 四类，其余前端调用会报错吗？

**结论（可实现）：**
- **B.2 假设（写入 Global Constraints）：** 未接通能力对应的 UI section/入口在 T7 禁用或隐藏，不发起请求；因此不会产生对未实现后端的调用。
- OpenAPI 只补 P0 的 8 条路由并重新生成（T5），生成合同其余声明保持现状但前端不触发。
- **风险留存：** 若某未禁用入口漏网仍调悬空接口，会 404。缓解：T7 逐项核对 EXPERIENCE.md 的“现有入口 P0 处置表”，T8 回归验证无未预期 404。

## G-6：Roster 列表数据能否支撑“待配置/可调试”状态

**质询：** 列表要区分待配置 vs 可调试，靠什么字段？

**结论（可实现）：** `Agent.active_config_has_model`（`agent.py:52`）即 runtime-ready 快速判据，列表项直接映射：`false → 待配置`，`true → 可调试`。运行时仍以 snapshot 内容复验（G-3），列表用 flag 做展示不影响安全。

---

## 跨任务约束（供 Global Constraints 引用）

1. 后端向前端 agent-id 契约对齐，adapter 只服务端解析绑定，拒绝客户端 app_id/tenant/snapshot。
2. 新建 Agent `active_config_is_published=False`；不批量改历史；readiness 以 snapshot 内容为准。
3. readiness 三层 fail-closed：前端禁发 / send_message 422 / worker 无 fallback。
4. 方案 A：仅实现 P0 8 条路由，未接通能力 UI 禁用或隐藏，不发请求。
5. 显式保存 + 内容 no-op 去重，不启用 autosave 产生 snapshot。

## Open Questions（P1/P2，不阻塞）

- Roster 的 Published/Draft 筛选与“待配置/可调试”并存展示方式（实现前澄清）。
- Build/Preview 两模式在真实可用性核验后的 disabled 文案。
- Access/Logs/Monitoring 在 P0 是否保留可点击，取决于路由与合同验收。
