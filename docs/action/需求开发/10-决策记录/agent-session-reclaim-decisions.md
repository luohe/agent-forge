> 状态: 已确认 | 日期: 2026-10-05

# 系统触发 / 浏览器交互 Session 的进程级回收（半惰性调度 + 两个阈值）

## 背景

Agent Runner（App 容器内 `:8080` 单进程）为每个 Session 持有一个 `SessionActor`，各自拉起一个
Claude CLI 子进程（`--resume=<session_id>`）。这些子进程在 run 结束 / 前端 SSE 断开后若不回收，
会在容器内累积成残留进程（此前实测单容器残留 4–6 个 `claude` 进程，每个约 208MB RSS）。

原有回收只在 `POST /sessions/{id}/runs` 的 `_post_run` 里调用 `reap_idle()`，而浏览器交互走的是
`POST /sessions/{id}/messages` + `GET /sessions/{id}/events`，因此浏览器路径的 session 从不触发回收，
导致进程持续堆积、无法收敛。Claude Agent SDK 自身**不提供**空闲超时回收机制——只有显式
`disconnect()` 和父进程退出时的 `atexit` 兜底。

## 决策

1. **半惰性调度器统一回收**（替代「按 run 时机回收」）：`SessionRegistry` 内起**单个** `asyncio.Task`
   加一个 `asyncio.Event`，在 actor 状态变化（run 结束、订阅者断开、session 创建/销毁，经
   `notify_state_change`）时被唤醒，或精确睡到 `_next_reclaim_deadline()` 算出的「最近到期时刻」再
   `reap_idle()`。空闲映射零轮询开销——没有 actor 临近到期时 park 在 Event 上等事件。
   删除原 `_post_run` 中的两处 `reap_idle()` 调用，回收逻辑统一收口到该任务。

2. **两个阈值分开**，由 env 覆盖：
   - `idle_reclaim_seconds`（默认 `_IDLE_RECLAIM_DEFAULT=30.0`，env `AGENT_RUNNER_IDLE_RECLAIM_SECONDS`）：
     回收「settled、无活跃 run、无 SSE 订阅者、空闲超阈值」的正常结束 session。
   - `stuck_reclaim_seconds`（默认 600.0，env `AGENT_RUNNER_STUCK_RECLAIM_SECONDS`）：
     兜「run 仍在跑（`has_active_run`）但 SDK 已静默超阈值」的卡死 run，强制 kill。语义独立于 idle，
     必须远大于单轮最长运行时间，不随 idle 阈值联动。

3. **SSE 订阅者是回收硬保护，且必须能被正确清除**：`_get_events` 须在 `finally` 中 `aclose()` 事件
   生成器，否则客户端断开时生成器的 `finally`（`_subscribers.discard` + `notify_state_change`）不执行，
   `subscriber_count` 恒 >0，`_next_reclaim_deadline()` 将全部 actor `continue`，调度器 park、永不回收。
   同时把 `SessionActor.events()` 返回类型从 `AsyncIterator` 精确为 `AsyncGenerator`。

4. **disconnect 失败不回弹 actor，留待重试**：`SessionActor` 将 `_closed`（teardown 已做）与
   `_disconnected`（SDK 子进程已释放）分离。`disconnect()` 失败时 `_disconnected` 保持 false、重置
   `_last_active`（用 idle 时钟做自然退避），actor 保留在 map，后续 sweep 的 `close()` 只重试
   `_disconnect_sdk()`；`SessionRegistry.close()` 仅在 `is_disconnected` 为真时 `pop`，`_self_recycle`
   （ephemeral）仅在 `is_disconnected` 为真时回调 `close_callback` 弹出。

5. **aiohttp 信号装配必须可 await**：`start_reclaim_scheduler` 为同步函数（返回 `None`），直接挂到
   `on_startup` 会因 aiohttp `await` 其返回值而抛 `TypeError`；改为 async 空壳 `_start`/`_stop` 包装。

## 阈值取值与内存依据（本轮讨论结论）

单个 Claude CLI 子进程实测约 **208MB RSS**。场景：**共享宿主机 64GB + 高并发**，每容器内存预算约
**32GB**。

| idle 阈值 | 同时活跃 session 上限（÷208MB） | 内存峰值风险 | 用户体验 |
|-----------|--------------------------------|-------------|---------|
| 30s  | ~157 session（**32GB 时） | 最低：停止即回收，几乎无堆积 | 切走再回来触发 resume 冷启动（数秒延迟，**可接受**） |
| 180s | 同上（活跃上限与阈值无关） | 中：停止后窗口内可堆积 ~96 个 | 3min 内切回命中活进程 |
| 300s | 同上 | 高：最坏 ~20GB 峰值 | 5min 内切回命中 |

- 「同时使用」的上限由**活跃 session 数 × 208MB** 决定，与 idle 阈值无关；idle 阈值只影响「停止后
  到回收之间」的残留堆积。
- 回收是否丢上下文：idle 回收只发生在 run 已正常结束（transcript 已落盘）后，回来 `--resume` 恢复历史，
  **不丢**；stuck 回收才可能丢「卡死前最后一段未落盘输出」，属故意兜底。
- 采纳值：**idle 保持 30s**（延迟可接受 + 内存最省 + 无堆积），`30s` 仅作 dev 默认，生产容器可按需用
  `AGENT_RUNNER_IDLE_RECLAIM_SECONDS` 覆盖为 180s/300s。

## 后果

**正面**：回收收口单任务，空闲零轮询；浏览器/系统触发/系统触发器（webhook/schedule）三类启动点都
经同一 `get_or_create` + 同一调度器覆盖；断连订阅者能正确清除；disconnect 失败不再产生孤儿进程或
孤儿 actor。

**负面 / 风险**：
- 30s 阈值下「切走再回来」必走 resume 冷启动（有数秒延迟），对重交互 workspace 型容器不友好——这类
  容器应通过 env 放宽到 180s/300s。
- 依赖 `events()` 生成器被正确 `aclose`；若未来新增 SSE 端点漏了 `finally: aclose`，会复现订阅者
  僵尸导致永不回收的问题。
- stuck 阈值 600s 是「SDK 静默」的时间下限，长 task/大文件容器需按需调大。

## 关联文档

- 架构: [App Runtime 架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)