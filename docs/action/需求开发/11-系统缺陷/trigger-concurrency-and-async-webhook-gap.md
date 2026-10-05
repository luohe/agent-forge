> 状态: 新建 | 严重度: 中 | 日期: 2026-10-04

# 触发链路缺少 session 并发闸与异步 webhook，高并发下会无界压垮 Agent runtime（含待确认项）

## 关联

- 发现于需求: trigger-agent-runtime-bridge（webhook/schedule 触发 Agent 会话链路）
- 相关决策: 无（本缺陷为设计缺口，相关取舍待立项，见「处置」）
- 代码位置:
  - 同步阻塞入口: `api/services/trigger/webhook_service.py:401`（`build_system_triggered_session_service().run(... celery_meta=None)`）
  - 触发汇聚出口: `api/services/agent_runtime_composition.py:157`（`build_system_triggered_session_service()`）
  - session 创建: `api/services/system_triggered_session_service.py:216`（`self._facade.create_session(runtime_request)`）
  - SessionRegistry（App 容器内，无全局并发上限）: `api/core/agent_sdk/application/runner/session_registry.py:33`（`self._actors: dict[str, SessionActor] = {}`）
  - 单 session run 队列（有界 256，仅事件流）: `api/core/agent_sdk/application/runner/session_actor.py:251`（`asyncio.Queue(maxsize=self._run_queue_size)`）
  - webhook 控制器: `api/controllers/trigger/webhook.py`（`handle_webhook`）

## 现象

触发入口（webhook / schedule 定时 / 服务 API，以及未来 Dify 平台触发器）最终都汇聚到
`build_system_triggered_session_service().run(...)`，**同步阻塞等待 Agent 运行完成**后才返回。
三个入口当前都无统一并发上限，高并发下会：
1. webhook 请求同步挂住（Agent 慢则调用方一直等），且**无背压**，外部可无界打进来。
2. 无界 session 直接压向 Agent runtime —— 每个 session = 一个 SDK/容器实例，最终打到 Docker 容器数 / 内存 / 模型 API 429。

（具体"会不会挂、挂在哪一层"取决于尚未核实的路由细节，见「待确认」。）

## 根因（定位）

- **已确认：缺少并发闸。** `SessionRegistry._actors` 是无界 dict，`get_or_create` 来一个建一个，
  全程无 `max`/`semaphore`/`capacity` 判定（[session_registry.py:33](api/core/agent_sdk/application/runner/session_registry.py#L33)）。
  唯一的信号量 `max_concurrency=16` 在 DB 凭据/模型的 `sql_credentials.py`/`sql_runtime_model.py`，与 session 并发无关。
  唯一有界队列是单 session 的 run 事件流（256），不作用于"session 总数"。
- **已确认：webhook 同步阻塞。** [`run(...)` 内 `celery_meta=None`](api/services/trigger/webhook_service.py#L401)，
  `SystemTriggeredSessionService.run` 内部阻塞 `_consume` 直到 terminal 才返回。
- **已确认：三入口无统一闸层。** webhook/schedule/服务 API 各自进 facade，没有一处对"开新 session"做总量判定。

- **待核实：闸的正确落点。** 之前结论倾向"API 侧 `create_session` 进程内计数"，但该结论依赖一个
  尚未读实代码验证的路由事实 —— `AgentSessionRuntimeFacade` 如何把 session 路由到 agent_node 派生出的
  **动态 App 容器**（容器由 agent_node 用 Docker socket 运行时 `docker run`，不在 compose 里）。
  若路由/放置是动态的，API 侧"进程内"计数未必能正确覆盖并发，可能需下沉到 agent_node 或改用 Redis 全局计数。

## 影响面

- 爆炸半径：平台级（任一入口高并发都能打垮共享的 Agent runtime），**暂不涉及安全**；但属主链路健壮性缺口。
- 不阻塞现有单触发功能（schedule/webhook 单次触发均可用），只在并发场景暴露。

## 待确认（设计沟通中的开放项，尚未定稿）

1. 并发上限值放配置高级设置（用户可自定）、默认 `10`，走 `dify_config`（同 `WEBHOOK_TRIGGER_TIMEOUT`，
   `api/configs/feature/__init__.py:1415`）—— 这是否采纳；默认 10 是否合理。
2. 闸的位置：倾向"每 app 一个上限"，但**落点到底是 API 侧 `create_session` 进程内，还是 App 容器内
   `SessionRegistry`，还是 agent_node / Redis 全局** —— 依赖上一条"路由细节"的核实结果。
3. 超限语义：由业务方自己处理（webhook→重试/429、schedule→跳过或重试、服务 API→错误码），闸只抛统一异常。
4. webhook 是否改纯异步（不等响应，立即返回 202 + session/run 标识），且**不保留同步场景**。
5. agent_node 与 App 容器是否分离部署（仓库已有 systemd unit + Redis 心跳分离形态），并发闸在分离后如何定位。

## 处置

- **待立项到需求池（独立需求，不在本 bug 内实现）**：为触发链路补"session 并发闸 + 异步 webhook"。
  - 本文件先记录设计缺口与开放项，待「待确认」项对齐后，转入 `01-需求池/` + `10-决策记录/` 正式设计。
- 本 bug 不撰写修复 commit；属"功能还没做"的边界，严格说是**需求缺口**而非代码已违背契约的缺陷，
  故状态标「新建」且不预先赋「已确认」，待路由事实核实后再定性为 bug 或需求。