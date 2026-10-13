> 状态: 新建 | 严重度: 中 | 日期: 2026-10-12 | 核对: 2026-10-13 对照当前代码，eager 尚未改为 launch 链下发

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

两条路径都依赖 Node 侧运行时内存字典 `_SESSION_ACTOR_KEY`。当前代码只在首条消息和首次 run 时由 `_record_session_actor` 写入（`http_surface.py` 的 `_messages`、`_runs`）。eager 发生在首消息之前，因此查不到 → 400 `unknown_session_actor`。

2026-10-13 核对：不存在 `agent-rag-retrieval-eager-open-actor-unknown.md`，工作区也没有把 actor 放进容器 launch。eager 和 search 仍共用这一次反查。本条记录的是这件架构债：两条路径对「调用方是谁」没有统一的正向来源。eager 的 400 由 [events 打开时写入 actor](../10-决策记录/agent-rag-retrieval-eager-open-actor.md) 提前写入时机来修，不在本条里改成容器自报身份。

## 根因（待核实）

- 已确认的历史成因：容器没有 tenant/user 身份（env 只有 `app_id`，见 `node_knowledge_invoker.py` 模块 docstring）。两条路径共用 Node 上的「运行时记录 actor」：谁先发首消息，谁就是调用方。
- 2026-10-13 核对：eager 没有改成 launch 链正向下发。`_knowledge_retrieval_call` 对 eager 和 search 仍是同一次 `_session_actor` 反查。

## 影响面

- 无安全/越权风险：`_session_actor` 读的是 Node 侧由容器转发来的可信 `actor_type/actor_id`，不是前端/工具 payload 直传（`http_surface.py:676-677` 已约束）。
- 影响是**可维护性与一致性**：`_SESSION_ACTOR_KEY` 是一处隐式运行时全局状态，承载「首消息才能补记 actor」的时序耦合，是同类时序 bug 的温床。若后续对 search 链路新增「首消息前」的检索触发点，会复现与 eager 同源的 400。

## 处置

- 本期：eager 的 400 用 [events 打开时写入](../10-决策记录/agent-rag-retrieval-eager-open-actor.md) 解决。search 继续用同一张字典，消息和 run 仍覆盖写入。字典保留。
- 后续（**独立立项，不在本次**）：评估让 search 也在调用时显式带 actor，再移除 `_SESSION_ACTOR_KEY`。动手前先确认它是否只剩检索这一处使用方。