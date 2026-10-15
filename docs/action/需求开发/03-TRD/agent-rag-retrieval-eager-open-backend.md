# eager 知识检索打开时序 — 后端 TRD

> 状态: 已完成 | 日期: 2026-10-13

## 关联文档

- 需求来源: [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md)
- 决策记录: [eager 的 actor 在 events 打开时写入](../10-决策记录/agent-rag-retrieval-eager-open-actor.md)
- 前端: [eager 知识预置状态](./agent-rag-retrieval-eager-open-frontend.md)
- 遗留缺陷: [两种检索的 actor 来源不一致](../11-系统缺陷/agent-rag-retrieval-actor-provenance-inconsistent.md)

## 概述

修 eager 在首条消息之前检索时找不到 actor 的时序，给这次检索一个短预算，并把预置结果做成可重放的终态事件。身份仍由 Node 反查，不进入容器。

## 时序

```mermaid
sequenceDiagram
    autonumber
    participant Host as Host
    participant Node as Node
    participant Runner as Runner

    Host->>Node: GET /events<br/>X-Dify-Actor-Type / X-Dify-Actor-Id
    alt 该会话中继计数为 0
        Node->>Node: 覆盖写入 actor
    else 已有中继
        Node->>Node: 不改 actor
    end
    Node->>Node: 中继计数加一
    Node->>Node: 固定 user_query 的向量写入 Redis，无滑动过期
    Node->>Runner: GET /events，不带 actor
    Runner->>Node: POST /internal/tool-call，只带 session_id
    Node-->>Runner: 用字典里的 actor 检索
    Note over Runner: connect 之前 prompt 已定稿<br/>终态留到 events() seed
    Runner-->>Host: runtime_state，然后 knowledge_*
```

发消息或开 run 不看中继计数，直接覆盖同一条记录并立刻生效。Runner `reap_idle` 不通知 Node。中继全部结束后计数回到 0，下一次 events 打开覆盖 actor，然后 `get_or_create` 才会再次 eager。

## 模块结构

| 文件 | 变更 |
|---|---|
| `application/session_runtime/facade.py` | `subscribe_events` 把 principal 传给 gateway |
| `application/session_runtime/ports.py` | `subscribe` 增加可选 actor 参数 |
| `adapters/node_session_gateway.py` | `subscribe` 把 actor 传给 client |
| `adapters/node_agent_client.py` | `open_event_stream` 在有 actor 时附加两个头 |
| `adapters/node_http_transport.py` | `open_get_stream` 合并额外头，保留 Authorization |
| `node/http_surface.py` | `_events` 在 `open_events` 前按中继计数写入，并预热固定提示词向量；`finally` 减计数 |
| `rag/embedding/cached_embedding.py` | `remember_query` 去掉该 key 的 600 秒 TTL；已记住的 key 不再被 `embed_query` 续期 |
| `rag/embedding/query_embedding_warmup.py` | 只预热非空 `user_query`，同一模型只算一次 |
| `tasks/create_agent_app_instance_task.py` | 发布解析配置时先预热，再组装运行环境 |
| `adapters/claude_agent_sdk_runtime.py` | eager 3 秒预算；`is_error`、超时、空结果不进 prompt |
| `application/runner/sdk_runtime_port.py` | `open` 带回知识预置结果 |
| `application/runner/session_actor.py` | 保存终态，`events()` seed 补发 |
| `application/runner/sse_events.py` | `knowledge_ready` / `knowledge_failed` / `knowledge_none` |

## 核心设计

中继表和 actor 表分开。actor 表的值仍是 `(actor_type, actor_id)`。中继表的值是当前 `_events` 调用计数。`open_events` 抛错时也要减计数，避免失败打开把槽位永久占住。

`actor_type` 只接受 `account`、`end_user`、`service_end_user`。缺头或类型不对时不写字典，events 照常打开。检索侧现有映射不变：`account` → `user_from=account`，其余 → `end-user`。

eager 预算常量放在 `claude_agent_sdk_runtime` 模块级，名为 `EAGER_KNOWLEDGE_BUDGET_SECONDS`，值为 `3.0`。`asyncio.wait_for` 包住一次 `invoker(...)` 调用。`NodeKnowledgeInvoker` 对 HTTP 4xx 返回的 `is_error` 结果不得进入 prompt。

配置里的 `user_query` 每次打开都是同一段文本，同一模型得到同一向量。Node 在 `open_events` 之前调用 `warm_app_user_query_embeddings`，把向量放进 Redis 并 `persist` 掉 600 秒滑动过期。向量检索仍每次执行。`generated_query` 继续走 600 秒缓存。查询向量不写入文档表 `embeddings`。预热失败只记日志，events 照常打开；本进程记住已成功的 `(app_id, snapshot_id)`，失败的下次 events 再试。发布实例时 `resolve_provisioning_config` 也会预热一次。

`open()` 在 `connect()` 之前得到结果：`injected`、`skipped`、`empty`、`failed`。`failed` 带原因，超时为 `budget_timeout`。`SessionActor.start()` 把非 `skipped` 的结果存下来。`events()` 在 `runtime_state` 之后、pending interaction 之前放入对应 `system` 事件。`start()` 期间订阅者为 0，不在那里 `_emit`。

## 验证方式

`uv run --project api pytest` 覆盖：

- facade `subscribe_events` 把 principal 传入 `subscribe`
- gateway 把 actor 传入 `open_event_stream`
- client 只在有 actor 时给 GET 加两个头，URL 不变
- Node：带头的首次 events 在 `open_events` 被调用时字典里已有 actor；中继未结束时第二次打开不覆盖；中继结束后下一次打开覆盖；无头不写；`open_events` 失败后计数回到 0
- eager：超时、`is_error`、空文本不改 system prompt；成功才追加
- `events()` 的第一个订阅者先看到 `runtime_state`，再看到知识终态

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| 多 worker 看不到这份内存 | 当前不支持同一节点地址后挂多个 worker，扩容加 Node（[ADR-7](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-7扩容以增加-node-为单位不在同一节点地址后挂多个-worker)） |
| 字典只增不减 | 键是会话 id，值是两个短字符串；身份更新靠「计数为 0 时覆盖」，不靠删除 |
| 预览不校验会话属于哪个 principal | 回收后的下一次打开使用当时的 header；不在这次改归属模型 |
| 进程重启后第一次打开仍要等一次 embedding | 预热发生在 Runner 的 3 秒预算之前；成功后同一快照不再调用网关 |
