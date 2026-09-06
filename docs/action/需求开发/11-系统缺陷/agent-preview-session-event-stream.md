> 状态: 已修复 | 严重度: 高 | 日期: 2026-09-05

# Preview 会话事件流缺陷：保存配置后进行中会话丢帧 + mid-turn 多连接瓜分同一事件队列

同源的两个缺陷合并记录（内部编号 B-1 / B-2）：都源于 preview 会话的 SSE 事件流用「单 Session 单调 sequence + 单读者队列」建模，与「容器可重建」「writer 层已支持 mid-turn」两个事实不匹配。

> **修复摘要（2026-09-05/06）**：已按「一 session 一长命 SSE 广播通道 + per-run 去重 + 全消息透传 + mid-turn 交织」四支柱重构落地，B-1/B-2 均已修复。随后又发现并修复一串相关回归（见文末「后续修复」）：R-1 保存配置重复渲染上一条回复、R-2 保存配置硬切在途 run、R-3 Console→Node events 500、R-4 重建丢凭证（退役入口 B）、R-5 Node→Runner 断连脏日志、R-6 退役入口 B 引入的「mid-session 手动删容器后无法自愈（500 死锁）」。

## 关联

- 发现于需求: [agent-config-injection](../01-需求池/agent-config-injection.md)（保存配置触发实例刷新）、[agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md)（会话对话前端）
- 面向未来诉求归口: [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)（HITL 双向通道 + mid-turn 是同一片「消息链路」，修复应统筹）
- 相关决策: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md#问答审批-hitl-双向通道第一刀最重一块架构级)（消息链路缺口 M-2/M-3、HITL↔permission 强绑定）
- 接口契约: [session-contract §3.4](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)（`sequence` 单调、SSE 事件）
- 前端 TRD: [claude-agent-sdk-client-migration-frontend](../03-TRD/claude-agent-sdk-client-migration-frontend.md)（:87/:211 要求 mid-turn；:103 单水位去重——二者冲突）
- 代码位置:
  - 前端去重: `web/features/agent-v2/agent-detail/configure/components/preview/session-command-state.ts:119`
  - 前端会话 hook: `web/features/agent-v2/agent-detail/configure/components/preview/hooks/use-agent-session.ts`
  - 前端输入框关 Send: `web/features/agent-v2/agent-detail/configure/components/preview/preview-thread.tsx:146`
  - 后端 sequence 源: `api/core/agent_sdk/application/runner/session_actor.py:61,248`（`_sequence` / `_next_seq`）
  - 后端单队列 + per-POST events(): `api/core/agent_sdk/application/runner/session_actor.py:55,93`
  - 后端 Runner surface pump: `api/core/agent_sdk/application/runner/http_surface.py:104-153`
  - 保存配置触发重建: `api/controllers/console/agent/roster.py`（composer PUT）→ `api/tasks/create_agent_app_instance_task.py`（refresh_agent_app_instance_config_task）→ `api/core/agent_sdk/adapters/docker_app_runtime.py:100`（container.remove force=True）

---

## B-1：保存配置后，进行中会话的新消息 SSE 到达前端但不渲染

### 现象（已实证）

1. 在 preview 面板一个已有多轮历史的会话中，保存配置（改提示词/模型等）。
2. 顶部出现「已保存。下一条消息将使用新配置并开始新会话」提示，但用户**未点「开始新会话」**，直接在旧会话继续发消息。
3. 后端正常回复，Network 中能看到 messages 的 SSE 帧（实测新帧 `"sequence": 0`），但页面**不渲染任何 assistant 回复**。
4. 刷新页面后回复正常显示。
5. 间歇性：有时正常——取决于容器重建（异步）是否已完成；刷新后该会话后续消息恢复正常。

### 根因（已确认）

保存配置 → composer PUT 检测到配置变更 → enqueue `refresh_agent_app_instance_config_task` → 容器 **destroy + rebuild**（`docker_app_runtime.py:100` `container.remove(force=True)`；bind-mount 的 transcript 目录保留，但容器进程被杀）→ 容器内 `SessionActor` 随进程销毁，其 `_sequence`（`session_actor.py:61`，per-actor **纯内存、无持久化** 计数器）归零 → 同一 platform `session_id` 下一条消息 `get_or_create` 新建 SessionActor，sequence 从 0 重启。

前端此时（用户已发过消息，`hasLocalActivityRef=true`，probe 不再重置 runState）`lastSequence` 停在重建前的高位。新帧进入 reducer 命中 `session-command-state.ts:119` 的 `if (event.sequence <= state.lastSequence) return state` → **逐帧静默丢弃**，连负责设置 `currentRunId` 的 `message_accepted` 也被丢 → `currentRunId` 不更新 → 后续 `message` 又因 `runId !== currentRunId` 二次丢弃。刷新走 `GET /preview/sessions/{id}` 投影、`lastSequence` 重置为 -1 才恢复。

**契约冲突**：`session-contract §3.4` 声明 `sequence`「单 Session 内单调递增」，但容器重建打破了它。前端严格按契约做去重没错，是运行时行为违背了自己声明的契约。

### 严重度：高（主链路：保存配置后旧会话续聊完全不显示，只能靠刷新自救）

---

## B-2：run 进行中发第二条消息（真 mid-turn），两个 SSE 连接瓜分同一事件队列

### 现象（架构分析确认，非偶发）

TRD（:87/:211）要求「输入框在生成过程中保持可用，支持 mid-turn 追加消息」。当前前端 `preview-thread.tsx:146` 用 `ThreadPrimitive.If running={false}` 在生成中关掉了 Send（只剩 Cancel），**暂时回避了这个缺陷**。一旦按诉求放开生成中发送，缺陷立即显现。

### 根因（已确认）

- `SessionActor` 只有**单一** `_out` 队列（`session_actor.py:55`）；`events()`（`:93`）每次调用新建一个 generator，但都 `await self._out.get()` 消费**同一个**队列。
- Runner surface `_post_messages`（`http_surface.py:104-129`）**每个 POST 各自调一次 `actor.events()`**。run 进行中开第二个 POST = 两个 pump 并发 `_out.get()`。
- `asyncio.Queue` 的 `put` 每次只唤醒**一个** getter（FIFO，非广播）。两个 pump 存活时事件被**瓜分**：run A 的 delta 一半被连接1 收、一半被连接2 抢走并误显示。
- `_pump_run_events`（`http_surface.py:132-153`）用首个 `message_accepted` 锁 `run_id` 过滤，但**修不了瓜分**：被「错的」pump `get()` 走的事件从队列消失，对的 pump 再也拿不到；且 pump2 在 run_id 仍为 None 时会把 run A 的 delta 直接写给连接2。

writer 层明确支持 mid-turn 排队（`session_actor.py:8-9,140-144`），但 SSE 传输层是「单 client 单 reader」设计（docstring 自述 §6.1）——**两者不匹配，是真实架构缺陷**。

注：**顺序轮次（发一条、等结束、再发下一条）是正常的**——pump1 在 run A 终态 return，连接1 关闭，POST#2 到来时只剩 pump2 独占。缺陷只在「run A 仍在流时开 POST#2」的真 mid-turn 重叠窗口触发。

### 严重度：高（阻断诉求 1「像 Claude 桌面端边跑边发」，且一旦放开会导致回复文本被撕裂到两个连接）

---

## 影响面

- **爆炸半径**：单 agent 会话内的渲染正确性；不涉及跨租户越权、不损坏持久化数据（transcript 完整，刷新可恢复）。安全边界无影响。
- **B-1 现网可触发**：任何编辑者保存配置后在旧会话续聊都会遇到，间歇性使其更易被误判为偶发。
- **B-2 当前被前端关 Send 掩盖**：不放开 mid-turn 不显现，但它是诉求 1 的直接前置障碍。
- **与 HITL（诉求 2）的叠加放大**：HITL 落地后 run 会长时间挂起等用户审批/回答（`can_use_tool`），使「保存配置杀容器中断在途 run」的窗口显著变大；且 HITL 会引入非 text/tool/result 的新事件类型，现有 reducer 三事件模型未建模。

## 处置

### 止血（可选，低风险，仅解 B-1）

前端在检测到「新 run 的 `message_accepted` 但 sequence 反而小于当前 lastSequence」时重置去重基线。只解容器重建归零一个场景，**不碰 mid-turn**（多连接并发下单水位重置仍会误丢，不能作为终态）。

### 终态（推荐，前后端一起，归口 [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)）

一次性把「消息链路」重构成能同时承载 重建归零 / mid-turn 多 run / HITL 的模型：

1. **后端**：把 SSE 传输层从「单 `_out` 队列 + per-POST events()」改为 **per-run 事件分发**（每个 run 独立的输出通道 / 或 fanout 广播 + run_id 路由），使并发连接不再瓜分同一队列。这是 B-2 的根治，也是 mid-turn 的前置。
2. **前端**：事件流从「单 Session 单调水位去重」改为 **per-run 分组模型**——事件按 `run_id` 归属各自 run，每 run 独立 sequence 空间做排序/去重，**不做跨 run 全局丢弃**；`message_accepted` 建立 run。天然兼容 B-1（重建后新 run 的 sequence=0 属于新 run 空间）+ B-2（多 run 并发）+ HITL 新事件类型。
3. **产品交互**：明确「保存配置」与「进行中会话」的关系——是强制开新会话（现有「开始新会话」提示的方向），还是允许旧会话续聊（需后端维持 sequence 单调 / 前端 per-run 容忍）。此点需产品决策，不是纯技术修复。

### 当前决定

用户 2026-09-05 决定：**先出设计文档、不改代码**。本缺陷记录即定位产出；per-run 重构的详细方案在 HITL 需求线统筹设计。

---

## 后续修复（2026-09-05 实施）

四支柱重构落地后，端到端验证又暴露两个相关回归，均已 TDD 修复：

### R-1：保存配置重复渲染上一条已回复内容

- **现象**：每保存一次配置，聊天区把「上一条已定稿的 assistant 回复」再渲染一次（同内容多气泡叠加）。
- **根因（已确认）**：保存配置 → 容器重建 → events SSE 断开 → 前端 `onError('stream_read_error')` → `use-agent-session.ts` 的 else 分支**无条件** `commitAssistantTurn(runState.answer, ...)`。但上一轮 `message_end` 只清 `isRunning/currentRunId`，`answer` 仍保留上一条完整回复（`session-command-state.ts` 的 `message_end` 分支）→ 流一断，这段已在 history 的旧回复被当残段又 commit 一次。
- **修复**：`handleStreamError` 的 commit 改为**仅在有在途 run**（`isRunning` 或 `currentRunId` 非空）时执行；上一轮已定稿则只重置基线、不 commit。回归测试 `does not duplicate the last finished turn when the stream errors with no run in flight`。

### R-2：保存配置硬切在途 run（无优雅停止）

- **现象**：在途 run 还在和大模型沟通时保存配置，容器被 `container.remove(force=True)` 硬杀，events 流拦腰切断，回复卡半句变 errored 残段；transcript 里那次 run 也残缺。
- **根因（已确认）**：重建路径（`PUT /composer` → `refresh_agent_app_instance_config_task` → Node `/recreate` → `manager.destroy`）**没有任何 interrupt 前置**。
- **修复（后端 graceful drain-before-rebuild，方案 B）**：Node `_recreate` 在 `manager.destroy` 前，best-effort 调用新增的 app 级 `POST /drain`（5s 封顶）；Runner 侧 `SessionActor.drain()` 复用 stop→`interrupt()`→`agent_stopped` 路径，新增 `_idle_event` 终态信号，`SessionRegistry.drain_all` 并发 drain 全 session。前端在既有 events 长连收到中性 `agent_stopped`（保留已生成文本、不报错）。drain 用 `self_check` 不冷启动、超时/异常照常 destroy。决策：只优雅停当前流式 run；超时上限 5s。
- **代码位置**：`api/core/agent_sdk/application/runner/session_actor.py`（`_idle_event`/`has_active_run`/`drain`）、`session_registry.py`（`drain_all`）、`application/runner/http_surface.py`（`POST /drain`）、`node/runner_proxy.py`（`drain`）、`node/http_surface.py`（`_recreate` 前置 drain）、`adapters/runner_http_client.py`（`request_json` timeout）。

### R-3：容器重建时 events 代理返回 500（graceful drain 副作用，端到端暴露）

- **现象**：在途保存触发重建时，前端 events 通道偶发一次 `GET .../events → 500`。
- **根因（已确认）**：graceful drain 让 events 流"活到"容器销毁那一刻（这正是 R-2 的目的）。容器 `destroy` 后，Node→Runner 的上游 SSE body 未发完即断，`httpx` 抛 `RemoteProtocolError: incomplete chunked read`；Console 层 `NodeHttpTransport.stream_get`/`stream_post` 的 `yield from response.iter_bytes()` 未捕获它 → 冒泡成 500。R-2 修复前是硬切、前端 events 早断，反而不暴露此路径。
- **修复**：`adapters/node_http_transport.py` 的 `stream_get`/`stream_post` 捕获 `httpx.RemoteProtocolError`，视为 SSE 代理的正常 end-of-stream（yield 已到帧后干净结束，`logger.debug` 记录），不再 500。前端既有兜底：events 干净结束 → `onDone` → 重连。回归测试 `test_stream_get_ends_cleanly_when_upstream_closes_mid_stream`。

### R-4：配置保存重建后容器丢凭证（Not logged in）—— lazy ensure 竞态

- **现象**：在途保存触发重建后，新容器里 Claude CLI 报 `Not logged in · Please run /login`。`docker inspect` 确认重建后的容器 env 只有 `CLAUDE_CONFIG_DIR`，无任何 `ANTHROPIC_*` 凭证。
- **根因（两轮 subagent + 实测确认）**：凭证只在 Console/Celery-worker 进程解析（`resolve_runtime_env`，实测能返回 `ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_BASE_URL`），经**入口 A**（带凭证 `POST /ensure`）注入。但 `RunnerProxy._base_url` 存在**入口 B（lazy ensure）**：每个 proxy 调用前 `locator.ensure(...)` **不带 runtime_env**；`ContainerManager.ensure` 只在新建时应用 env、复用时丢弃。重建 = `/recreate`（destroy + 弹 ref）**然后**独立的带凭证 `/ensure` 两次调用；两者之间的"无容器"窗口里，前端 events 重连触发入口 B 用**无凭证** fallback env 抢先冷启动容器，随后带凭证 `/ensure` 发现容器已存在 → 复用、丢弃凭证。逐路径确认：serviceable 状态只能经带凭证入口 A 达到，故所有 serviceable 门控端点的容器必由 A 建好，入口 B 冗余；唯一独占依赖 B 的是无门控的 `GET /sessions`（list）。
- **修复（退役入口 B）**：`RunnerProxy._base_url` 改为只 `self_check` 解析端点、绝不 `ensure`（拿不到端点 → `RunnerNotReachableError`，与 `drain` 一致），从 `_ContainerLocator` 协议删除 `ensure`；`PreviewSessionListApi.get` 加 serviceable 门控（非 serviceable → 返回 `[]`、不打 node）。容器**只**由带凭证的控制面路径创建，竞态与无凭证容器从根上消失。回归测试 `test_base_url_never_ensures_only_self_checks`、`test_list_returns_empty_without_node_call_when_not_serviceable`，并 flip 原锁定 ensure 行为的 `test_stream_*`。
- **代码位置**：`api/core/agent_sdk/node/runner_proxy.py`（`_base_url` 只 self_check + 删协议 `ensure`）、`api/controllers/console/agent/preview_sessions.py`（`PreviewSessionListApi.get` serviceable 门控）。

### R-5：Node→Runner events 流在容器销毁时抛未捕获异常（脏日志）

- **现象**：重建/drain 销毁容器瞬间，Node 日志出现一条 `ServerDisconnectedError` / `ClientPayloadError` traceback（来自 `_events` → `stream_events` → `stream_sse_get`）。
- **根因（已确认）**：与 R-3 同源、另一半链路。R-3 修的是 Console→Node（httpx `RemoteProtocolError`）；这半是 Node→Runner（aiohttp）的 `stream_sse`/`stream_sse_get` 的 `async for ... iter_any()` 未捕获连接/负载中断异常 → 冒泡到 Node handler。不影响前端（R-3 已保证 Console→浏览器 干净结束+重连），仅脏日志。
- **修复**：两个流方法在 `async for` 外捕获 `(aiohttp.ClientConnectionError, aiohttp.ClientPayloadError)`（实测真实中途关连接抛 `ClientPayloadError`，断连抛 `ServerDisconnectedError`；二者共同基类 `ClientError` 太宽，故列元组精准覆盖，不吞 `ClientResponseError` HTTP 状态错误），视为正常 EOF、`logger.debug` 记录。回归测试 `test_stream_sse_get_ends_cleanly_on_connection_drop`、`test_stream_sse_ends_cleanly_on_connection_drop`。
- **代码位置**：`api/core/agent_sdk/adapters/runner_http_client.py`（`stream_sse`/`stream_sse_get`）。

### R-6：mid-session 手动删容器后无法自愈（发消息/Retry 都 500）—— 退役入口 B 引入的自愈缺口

- **现象（用户实测）**：`docker rm` 掉某 App 容器、**不重启 agent-node 进程**、DB 实例行仍是 `ready`。此后发消息报 500；点前端 Retry 也报 500（internal server error）。系统永不自愈。
- **成因背景**：R-4 退役入口 B（lazy ensure）修好了「重建丢凭证」，但顺手也退役了唯一那个「容器丢失时自愈」的旧机制（旧 lazy ensure 的 stale-ref 守卫会重建容器，虽无凭证）。容器现在只由带凭证控制面创建 —— 但「容器物理消失、DB 却说 ready」这个状态没有任何回路能把它导向带凭证重建。
- **根因链（3 个 Explore agent + 实测 curl 确认，5 个叠加缺口）**：
  - **缺口 A（主因·触发缺口）**：没有任何机制把 DB 行从 READY 翻成非 serviceable。唯一翻 UNAVAILABLE 的 `PgNodeRegistrar._invalidate_stale_instances`（`pg_node_registrar.py:47-68`）只在**节点重启**时触发；无周期 reconciler、心跳不扫 `agent_app_instances`。于是 DB 粘在 READY，控制器 `_SERVICEABLE_STATUSES={READY,RUNNING,STOPPED}`（`preview_sessions.py:56`）判定可服务→直接代理 node，永不进入 `_provision_and_report_initializing`、永不触发重建。
  - **缺口 B（destroy 非幂等）**：`ContainerManager.destroy`（`container_manager.py:99-103`）不像 `ensure` 那样 label-index 复核缓存 ref；持 stale ref 时 recreate→destroy 抛 `docker.NotFound`→node `/recreate` 500→`refresh_config` 的 `_node_recreate` 在 `_ensure_node_and_finalize` 的 try **之外**（`agent_app_instance_service.py:306-308`）→带凭证 ensure 永不执行、重建中断。
  - **缺口 C（self_check 无 stale-ref 守卫）**：`ContainerManager.self_check`（`container_manager.py:105-110`）持 stale ref 时 `inspect(过期id)`→`docker.NotFound` **冒泡出 self_check**（不是 `RunnerNotReachableError`）→node `_session_messages`/`_messages` 只 `except RunnerNotReachableError` 不认 docker NotFound→**裸 500**（实测 curl 确认）。
  - **缺口 D（前端把 409 initializing 降级 unavailable）**：`session-transport.ts:95` `INSTANCE_FAULT_CODES` 漏 `app_instance_initializing`；`use-agent-session.ts` handleStreamError 把任何 `409 && !maintenance` 当 unavailable；详情探针 effect 依赖不含 instanceStatus，见 ready 即停、mid-session 丢容器不再武装→钉在 Retry。
  - **缺口 E（次要·本次不修）**：generation 从不自增，并发 refresh 无 fence；仅靠节点 per-app asyncio.Lock 兜底。
- **修复（甲案：Console 事件驱动，让「容器物理消失」成为一路可识别到 Console 的干净信号）**：
  - **Part 1（缺口 C）**：`self_check` 加 `ensure` 同款 stale-ref 守卫 —— label-index 复核缓存 ref，容器已消失则 `_refs.pop` 返回 None，不让 docker NotFound 冒泡→proxy 得干净 `RunnerNotReachableError`。
  - **Part 2（缺口 B）**：`destroy` 同样 label-index 复核 —— ref 存在但 label 查不到则只 pop、不调 `_runtime.destroy`，recreate 幂等不再 500。
  - **Part 3-node（缺口 A 核心）**：`_messages`/`_stop`/`_session_messages` catch `RunnerNotReachableError`→返回 **409 `{"code":"runner_container_gone"}`**（不再裸 500）；`_sessions_list` 维持 `→[]`（纯枚举，冷启动空列表是对的，不触发翻状态）。
  - **Part 3 翻译层**：新增领域异常 `RunnerContainerGone`（`exceptions.py`，非 `AppInstanceError` 子类 —— 它是节点物理事实，非 DB 状态）；`NodeHttpTransport.post`/`get` 在 transport 边界把 409 `runner_container_gone` 翻成它（保持 client/controller httpx-agnostic）。
  - **Part 3-Console**：`_heal_container_gone(service, resolved)` = `transition(UNAVAILABLE, generation=)` + `_trigger_rebuild`；messages/stop catch→heal→raise 409 initializing；detail catch→heal→返回 200-body `instance_status:"initializing"`（前端探针主自愈通道）。
  - **Part 4（缺口 D）**：`INSTANCE_FAULT_CODES` 加 `app_instance_initializing`；handleStreamError 给 initializing 单独分支（先于宽泛 409 分支）→ `setInstanceStatus('initializing')` + bump `reprobeNonce`；详情探针 effect 依赖加 `reprobeNonce`（不加 instanceStatus，避免每次状态写都重跑/清乐观状态/ready→重跑循环），用 `lastProbedSessionIdRef` 区分「真 session 切换」与「同 session 重探」以保护乐观状态。
- **代码位置**：`api/core/agent_sdk/node/container_manager.py`（self_check/destroy 守卫）、`node/http_surface.py`（3 端点 409 + `_container_gone_response`）、`adapters/node_http_transport.py`（409 翻译）、`core/agent_sdk/exceptions.py`（`RunnerContainerGone`）、`controllers/console/agent/preview_sessions.py`（`_heal_container_gone` + 3 端点 catch）、`web/.../preview/session-transport.ts` + `hooks/use-agent-session.ts`（前端不降级 + 探针重触发）。
- **验证**：后端单测 268 绿（含新增 self_check/destroy stale-ref、3 端点 409、transport 翻译、Console heal 用例）；前端 26+159 绿（含 mid-session 丢容器自愈、events 409 initializing 不降级）。**E2E 实证**（复现场景：`docker rm` + agent-node 不重启 + DB ready）：node session_messages→**409 `runner_container_gone`**（原裸 500）、list→**200 `[]`**、transport→**抛 `RunnerContainerGone`**、`_heal_container_gone`→翻 UNAVAILABLE + 触发重建、自愈重建容器**带完整凭证**（`ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_BASE_URL`）。死锁彻底打破：不再 500、不再 Not logged in、不再卡死。
