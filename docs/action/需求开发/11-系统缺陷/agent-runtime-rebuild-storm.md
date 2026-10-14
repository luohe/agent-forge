> 状态: 已修复 | 严重度: 中 | 日期: 2026-10-14

# 一次配置变更会把同一角色的 Agent 容器连续重建多次

一次快照变更之后，preview 与 published 会在几秒内各跑多轮重建。worker 串行执行时，上一轮刚回到 ready，下一轮又 claim 新 generation 并换掉容器。进行中的会话因此连续收到 409。

## 关联

- 发现于需求: [agent-config-injection](../01-需求池/agent-config-injection.md)（保存配置后异步重建容器）
- 代码位置:
  - 漂移入队: `api/core/agent_sdk/application/session_runtime/facade.py` `_maybe_refresh_on_drift`
  - 409 自愈: `api/core/agent_sdk/application/session_runtime/facade.py` `_heal_container`
  - 单飞入队: `api/tasks/create_agent_app_instance_task.py` `queue_agent_app_instance_refresh`
  - 指纹一致则跳过: `api/services/agent_app_instance_service.py` `refresh_config`
  - 调用点: `api/services/agent_runtime_composition.py`、`api/controllers/console/agent/roster.py`

## 现象

2026-10-14 15:12:11–15:12:15（本地时间），应用 `4a368af5-9843-4a74-9d4c-bfe6bdd6e469` 的 published 容器在 4 秒内跑了 5 个重建任务：3 次 recreate，中间夹 2 次 ensure。没有 `POST /publish`。触发是配置页自动保存改了共享的 active snapshot，随后打开已发布应用。

preview 同样会在自动保存和随后的 409 上连续重建。新建 session 本身不创建容器，频繁出现的新容器都是这些重建。

契约要求：一次漂移只排队一次重建；当前请求继续用旧容器；applied 指纹已经等于 desired 时，后续任务不再换容器。这三次在该次跟踪里都没有成立。

## 根因（已确认）

1. 多个并发请求在 worker claim generation、把行打成 initializing 之前，都看到 ready 且指纹不一致，各自 `delay()`。`INITIALIZING` 挡不住已经进队列的任务。
2. `refresh_config` 对仍可服务的实例总是 claim 新 generation 再 recreate。worker `-c 1` 时任务串行，上一个任务结束后行回到 ready，下一个任务再次重建。ensure 在 generation 更新时也会换掉容器。
3. recreate 先拆掉容器，进行中的 messages/events 返回 `runner_container_gone`。`_heal_container` 不看 generation 是否已经前进，直接标 unavailable 再入队，于是风暴继续。

preview 与 published 共用 `active_config_snapshot_id`。配置页保存因此会让已发布容器在下一次打开时看起来漂移。这是预期的一次重建，不是五次重建的原因。

## 影响面

- 单个 app 的 preview、published 各自受影响。不跨租户，不改 transcript 与 workspace 的宿主持久化目录。
- 重建窗口内该角色的会话消息和事件流 409，用户看到发送失败或会话空列表。
- generation 被无意义地推高。节点上的容器被反复删除和拉起。

## 处置

已修复，与本记录同一提交。三处一起生效：

1. 按 `(app_id, role)` 用 Redis `SET NX EX 120` 单飞入队。任务 `finally` 释放；`delay()` 失败时也释放。
2. 实例仍处于 ready/running/stopped，且 applied 指纹等于当前 active snapshot 时，`refresh_config` 直接返回，不再 claim。unavailable 仍走 ensure，避免节点重启后容器起不来。
3. 409 时重读实例。generation 已变，或状态是 initializing/maintenance，则不再标 unavailable、不再入队。同一 generation 的容器真消失，仍自愈一次，由单飞槽合并重复入队。

单测覆盖单飞、指纹跳过、unavailable 仍 ensure、generation 已前进时不再 heal。相关用例 112 通过。页面核对：改一次配置后该角色只重建一次；配置不变再打开不再重建；停掉容器后只拉起一次。
