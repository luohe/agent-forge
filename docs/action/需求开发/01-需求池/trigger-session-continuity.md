> 状态: 已确认 | 日期: 2026-10-24

# 需求池条目:触发器会话持续性(trigger-session-continuity)

## 一句话需求

让触发器(schedule / webhook / plugin)能够支持"持续沟通"——同一个触发器或同一外部实体(如 IM 群、工单、订阅源)跨多次触发维持同一条 agent 会话,而不是每次触发都从零开始。

## 背景与现状

当前实现下,三种触发器(`schedule` / `webhook` / `plugin`)在 Celery 任务层都硬编码 `TriggerContext.session_id=None`,每次触发都新建一个 Published runtime session:

- `api/tasks/workflow_schedule_tasks.py:58`
- `api/tasks/webhook_tasks.py:77`
- `api/tasks/trigger_processing_tasks.py:233`

这意味着:
- schedule 每天巡检 agent 不记得昨天巡检发现了什么;
- webhook 多次同一工单回调,agent 不记得上一轮的处置;
- plugin(如京 me)同群多次 @ 机器人,机器人无法维持对话上下文。

`TriggerContext.session_id` 契约本就支持续跑(`None`=新建,非 `None`=续跑),但首期触发源全部写死 `None`,等于主动放弃复用。缺陷与决策历史见 [trigger-agent-runtime-bridge PRD](../02-PRD/trigger-agent-runtime-bridge.md) 与 [trigger-concurrency-and-async-webhook-gap](../11-系统缺陷/trigger-concurrency-and-async-webhook-gap.md)。

## 问题陈述

持续沟通 ≠ session 复用,它是用户层面的承诺。要兑现这个承诺,需要两件基础设施配合:

1. **会话分流机制**(`ConversationKey`):一次外部事件属于哪条对话主线,由触发器配置或插件自己决定;
2. **会话归属查询**(`find_session_by_conversation_key`):runtime/facade 层提供"按 conversation_key 反查最近活跃 session"能力,支持跨进程、跨实例命中。

当前两件都不存在或仅有半成品:
- `session_store=None`(`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:432`),transcript 依赖容器 `claude/` 目录,跨进程/跨实例 resume 不可靠;
- TriggerContext 没有 conversation_key 字段;
- facade 没有"按 key 反查 session"接口。

## 用户故事(摘要)

- 作为业务方,我配置一个京 me 群机器人,**同一个群**重复 @ 机器人时,机器人能记得之前的对话;
- 作为工程师,我接一个工单系统 webhook,**同一个 ticket** 多次回调时,agent 能延续上下文;
- 作为业务方,我配置"每日巡检" schedule,巡检 agent **跨天**记得之前的发现,可以做对比和演化追踪;
- 作为配置者,我**明确选择**会话策略(每次新对话 / 同一对话 / 按字段分流),不是被默认行为绑定。

## 不在本需求范围

- 跨 App、跨 runtime_role 的 session 共享;
- 触发器会话的人工接管 / HITL(独立需求);
- chat 与 trigger 通道的统一(独立需求);
- session 上下文窗口管理 / token 阈值 rotate / pinned_facts / summary(runtime 职责,不在胶水层);
- 通过 prompt 回灌历史 transcript(memory 换皮,禁区)。

## 优先级与分期

| Phase | 范围 | 价值 |
|---|---|---|
| **P1** | ConversationKey 抽象 + facade 反查接口 + trigger 三源接入 + 显式降级 | 可观测、可尝试、不撒谎 |
| **P2** | runtime `session_store → PG` + transcript bind mount + `_actors` GC | 同 App 跨进程 durable resume |
| **P3** | per_event_source / per_user 等更细粒度分流(依赖 P2);chat↔trigger 共享(独立需求) | 业务级连续性 |

## 关联文档

- 上游 PRD: [trigger-agent-runtime-bridge](../02-PRD/trigger-agent-runtime-bridge.md)
- ADR: [trigger-session-continuity-decisions](../10-决策记录/trigger-session-continuity-decisions.md)
- PRD: [trigger-session-continuity](../02-PRD/trigger-session-continuity.md)
- 现有缺陷: [trigger-concurrency-and-async-webhook-gap](../11-系统缺陷/trigger-concurrency-and-async-webhook-gap.md)
- 现有决策(裁决相关): [agent-session-management-decisions](../10-决策记录/agent-session-management-decisions.md) 决策 13/14
