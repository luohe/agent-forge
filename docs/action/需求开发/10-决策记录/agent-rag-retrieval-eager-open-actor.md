> 状态: 已确认 | 日期: 2026-10-13

# eager 知识检索的 actor 在 events 打开时写入，不进容器

## 背景

`user_query`（eager）在 Runner `SessionActor.start()` → `open()` 里、`client.connect()` 之前检索并写入 system prompt。这次检索 POST 回 Node `/internal/tool-call`，用 `_session_actor` 读内存字典 `_SESSION_ACTOR_KEY`。

该字典目前只在 `_messages` 和 `_runs` 里写入。预览和已发布会话都是先 `subscribe_events` 再发消息，所以 eager 发生时字典还是空的，返回 400 `unknown_session_actor`。`NodeKnowledgeInvoker.eager` 不看 `is_error`，这段错误文本还会被拼进 system prompt。

`subscribe_events` 持有 `request.principal`，校验完归属就丢掉。Host → Node 的 events 是 control-plane Bearer 的 GET。Node → Runner 的 events GET 不需要、也不应携带用户身份。

## 决策

1. actor 只加在 Host → Node 的 events GET 上，用请求头 `X-Dify-Actor-Type`、`X-Dify-Actor-Id`。不放 query：Node 使用 aiohttp 默认 access log，`%r` 含 query。不放到 Node → Runner，容器继续只传 `session_id`。
2. Node 在 `open_events` 之前写入 `_SESSION_ACTOR_KEY`。写入条件是该 `(app_id, role, session_id)` 当前没有正在中继的 events 连接。已有中继则不改。`_messages` / `_runs` 仍立即覆盖。
3. 不用 300 秒墙钟。Runner 的 `idle_reclaim_seconds=300` 只在没有订阅者时回收；活着的 SSE 不刷新写入时间。墙钟会在长连接期间让后来的订阅者换掉 actor，随后同回合里的 search 会用错人。中继计数和「没有订阅者才回收」是同一条件，而且发生在第一次 `await` 之前，单线程事件循环里检查和加一是原子的。
4. 字典不删除。断开中继只把计数减到 0。下一次打开因为计数为 0 会覆盖成这次的 principal，eager 用新人。条目留到 Node 进程退出。每条是两个短字符串，不按请求增长。
5. 检索失败、超时、空结果都不写入 system prompt。eager 有 3 秒整体预算，超时后会话照常 `connect()`，靠 search 兜底。
6. 知识预置终态用单独的 `system` 事件 `knowledge_ready` / `knowledge_failed` / `knowledge_none`，在 `events()` 的 seed 里、`runtime_state` 之后发出。不塞进 `runtime_state`：那个事件在切换模型和权限时还会再发。
7. 去掉 `_SESSION_ACTOR_KEY`、让 eager 和 search 各自正向带 actor，不在本期。见 [身份来源不一致](../11-系统缺陷/agent-rag-retrieval-actor-provenance-inconsistent.md)。

## 后果

- eager 和 search 仍共用一次反查。差别只是 eager 的写入提前到 events 打开、且当时没有别的中继。
- 预览归属 `PreviewAppScopedSessionOwnership.require` 不绑定 principal。会话被回收后，下一个打开 events 的人会成为 actor。这是当前归属模型下的结果，不是这张字典新开的跨应用通道。键里有 `app_id` 和 `role`。
- 一个节点地址后面不挂多个 worker。扩容条件见 [ADR-7](./claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-7扩容以增加-node-为单位不在同一节点地址后挂多个-worker)。本期不把 `_SESSION_ACTOR_KEY` 移出进程。
- 第一条连接一直不断、中间没有新消息时，旁观者不能换 actor。连接都断了之后，下一次打开会换。
