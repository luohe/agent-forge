> 状态: 已完成 | 严重度: 中 | 日期: 2026-10-12 | 核对: 2026-10-14 eager 的 400 已修复；三条疑点都不构成缺陷；同一节点地址后不挂多个 worker

# 知识库检索两种模式的 actor 身份来源不一致（eager 反向映射 / search 首消息后兜底）

## 关联

- 发现于需求: 知识库检索工具全链路接入（agent-rag-retrieval-tool）
- 相关决策: 知识库检索在容器侧「决策 0：永不在容器内执行」，统一回 Node 执行（见 `node_knowledge_invoker.py` 模块 docstring）
- 代码位置:
  - 身份反向映射（运行时记录）: `api/core/agent_sdk/node/http_surface.py:522`（`_record_session_actor`）、`:549`（`_session_actor`）
  - 检索调用方取身份: `api/core/agent_sdk/node/http_surface.py:707`（`actor = _session_actor(...)`, eager 与 search 共用此路径）
  - eager 触发点: `api/core/agent_sdk/adapters/node_knowledge_invoker.py:66`（`eager`）
  - search 触发点: `api/core/agent_sdk/adapters/node_knowledge_invoker.py:58`（`search`）

## 现象

知识库检索分两种模式，身份（actor）来源在架构上不对称：

1. **`user_query`（eager）**：在会话 `open()`（SSE 建立）时注入 system prompt，此时走 `_session_actor` 反向查 `_SESSION_ACTOR_KEY`；
2. **`generated_query`（search 工具）**：模型在对话中主动调 `mcp__knowledge__knowledge_base_search`，同样走 `_session_actor` 反向查。

两条路径都依赖 Node 侧运行时内存字典 `_SESSION_ACTOR_KEY`。修复前只在首条消息和首次 run 时由 `_record_session_actor` 写入，eager 发生在首消息之前，因此 400 `unknown_session_actor`。

2026-10-14：eager 的 400 已由 events 打开时写入解决，见下方「处置」。身份仍是这一次反查，没有改成每次检索正向携带，也没有放进容器 launch。这在当前单进程 Node 上不是缺陷。

## 根因（已确认，属修复前）

容器没有 tenant/user 身份。eager 和 search 都回 Node，用 `_session_actor` 读 `_SESSION_ACTOR_KEY`。修复前这张表只在首条消息和首次 run 写入，eager 发生在那之前。修复后 events 打开时先写入，两次检索仍是同一次反查。

## 影响面

- 修复前：已配置 `user_query` 的会话在打开时检索 400。
- 修复后：正常打开不再因此 400。actor 来自 Host 已认证的 principal，不是容器自报。同一节点地址后不挂多个 worker，见 [ADR-7](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-7扩容以增加-node-为单位不在同一节点地址后挂多个-worker)。

## 处置

已修复。eager 的 400 用 [events 打开时写入 actor](../10-决策记录/agent-rag-retrieval-eager-open-actor.md) 解决：Host 把 principal 放进 `X-Dify-Actor-Type` / `X-Dify-Actor-Id`，Node 在转给 Runner 之前写入 `_SESSION_ACTOR_KEY`。eager 和 search 读同一张表。发消息和开 run 仍立刻覆盖。字典保留，不随每次检索正向携带。

### 2026-10-14 复核：三条疑点都不是要修的问题

1. **后发消息会换掉检索身份。** 这是既定规则：谁发了消息，谁就是后面这次检索的调用方。只打开页面、不发消息的人换不了。同一个人先打开再发送，身份不变。`InnerKnowledgeRetrievalService` 不按用户做数据集权限过滤，换人也不改变搜到的内容。
2. **网页用户和服务 API 用户写成同一种。** `end_user` 和 `service_end_user` 都变成 `user_from=end-user`。检索不用这个标记决定结果；查询日志按终端用户记，用户 id 仍然是各自的。`invoke_from` 没有进入 `KnowledgeRetrievalRequest`。
3. **改模型或改权限抢在打开会话之前。** `set_model` / `set_permission_mode` 要求调用人已经发过消息并持有接管权（`RedisTakeoverRegistry`，生产在 `agent_runtime_composition` 装配）。发消息时身份已经写入，会话也已经打开。之后改模型不会再跑一次知识预置。没发过消息的请求在 facade 被拒绝，到不了 Runner。

### 进程内反查

`_SESSION_ACTOR_KEY` 留在 Node 进程里。当前功能不支持在同一个节点地址后面挂多个 worker，扩容是加一台 Node。条件与原因记在 [ADR-7](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-7扩容以增加-node-为单位不在同一节点地址后挂多个-worker)。本缺陷不再把这当作未修复项。