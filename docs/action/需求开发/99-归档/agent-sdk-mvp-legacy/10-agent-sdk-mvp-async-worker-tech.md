# Agent Worker 异步执行层技术选型

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 已确认 | 日期: 2026-08-09）

## 关联文档

- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)（第 6 节 Worker 进程设计、第 13 节实现修正）
- 架构决策: [agent-sdk-mvp-architecture-decisions](./10-agent-sdk-mvp-architecture-decisions.md)（Q8 部署方式）

## 背景

Agent Worker 需要 asyncio 事件循环来管理 Claude SDK subprocess 和并发 I/O。需要决定：直接使用 Python 原生 asyncio，还是引入社区 async 任务队列框架（如 Taskiq）。

## 候选方案

### 方案 A：原生 asyncio（选定）

```python
async def main():
    redis = await aioredis.from_url(...)
    semaphore = asyncio.Semaphore(CONCURRENCY)
    while True:
        _, payload = await redis.brpop("agent_tasks")
        asyncio.create_task(dispatch(json.loads(payload), redis, semaphore))
```

### 方案 B：Taskiq（asyncio 原生任务队列，2.2k stars）

```python
broker = ListQueueBroker(url="redis://localhost:6379", queue_name="agent_tasks")

@broker.task(retry_on_error=False)
async def run_agent(payload: dict, context: Annotated[Context, TaskiqDepends()]):
    ...
```

### 方案 C：Celery asyncio pool（社区实验性方案）

celery-aio-pool（v0.1.0rc8）或 celery-pool-asyncio（已停更）。

## 决策：方案 A（原生 asyncio）

## 理由

### 1. 投递端兼容性（决定性因素）

Flask 主服务是 gevent 同步项目。Taskiq 官方明确声明 "It doesn't work for synchronous projects. You won't be able to send tasks synchronously."

| 投递方式 | Flask gevent 兼容 |
|---------|-----------------|
| `redis.lpush("agent_tasks", payload)` | 同步直接调用 |
| `await run_agent.kiq(payload)` | 不兼容，需要 `asyncio.run()` 包装 |

`redis.lpush()` 在 Flask gevent 下零摩擦，Taskiq 需要额外的同步-异步桥接层。

### 2. 需求匹配度

当前 Agent Worker 的核心循环只需要：brpop + create_task + semaphore（~50 行代码）。

不需要 Taskiq 的核心能力：

| Taskiq 能力 | Agent Worker 是否需要 |
|------------|---------------------|
| 多 broker 适配 | 否，只用 Redis |
| Result backend | 否，结果通过 BroadcastChannel 推送 |
| 定时调度 | 否，已有 Celery Beat |
| 自动重试/退避 | 否，G-9 决策了不做自动恢复 |
| 多队列路由 | 否，POC 只有一个队列 |
| 中间件链 | 否，无此需求 |

删除测试：去掉 Taskiq 后需要自写的代码 ≈ 50 行（brpop 循环 + semaphore + SIGTERM handler）。不值一个外部依赖。

### 3. Celery asyncio 现状

- Celery 6.0 Milestone：Due 2026-05-30（已过期），7% complete，短期无望
- 社区方案（celery-aio-pool、celery-pool-asyncio）全是实验性质
- Celery 的"异步"是指"后台异步投递执行"（分布式调度），不是 Python asyncio 协程

### 4. 与现有架构的关系

```
定时触发: Celery Beat → Celery task → redis.lpush → Agent Worker
Web 触发: Flask → redis.lpush → Agent Worker
```

Celery 做调度层（Beat + 投递），Agent Worker 做执行层（asyncio）。两者通过 Redis list 解耦，职责清晰。

## 迁移触发条件

当以下任一需求出现时，重新评估是否引入 Taskiq：

- 需要多种 Agent 队列 + 不同优先级/路由策略
- 需要复杂的重试/退避/死信队列
- Flask 迁移到 async 框架（FastAPI），投递端兼容性不再是问题
- Agent Worker 的调度逻辑超过 200 行，原生 asyncio 难以维护

迁移代价评估：只需替换投递/消费层的胶水代码（brpop → Taskiq broker），核心 `run_agent()` 函数不受影响。

## 后果

**正面：**
- 零新依赖，减少维护和升级风险
- 投递端和 Flask gevent 天然兼容
- 代码量极小（~50 行），容易理解和调试

**负面：**
- graceful shutdown、健康检查需要自己实现（~30 行额外代码）
- 未来复杂调度需求需要手动扩展或迁移框架

**风险：**
- 如果后续 Agent 类型增多（不同模型、不同工具集），单队列 + semaphore 可能不够 → 通过 payload 字段区分 + 多个 semaphore 可缓解，极端情况迁移 Taskiq
