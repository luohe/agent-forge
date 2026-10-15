# TRD — Agent 知识检索（knowledge.sets 接活）后端

> 状态: 已完成 | 日期: 2026-10-14 | 口径: 一期检索接入已验收

## 关联文档

- 需求来源: [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md)
- 架构梳理: [Agent RAG 知识库编排层现状梳理](../04-架构设计/agent-rag-retrieval-tool-topology.md)
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（决策 18 — knowledge.sets/RAG）
- 后续时序修复: [eager 的 actor 在 events 打开时写入](../10-决策记录/agent-rag-retrieval-eager-open-actor.md)

---

## 一、背景：为什么做这件事

### 现状问题（实证）

Agent v2 前端「知识」面板让用户配置知识检索集（`knowledge.sets`），数据能保存进 `AgentSoulConfig.knowledge`，但**后端 Agent 运行时完全不消费这个字段**——检索配置「只存不读」。

举证（相对 `api/`）：

1. 四个知识模型 `AgentKnowledgeSetConfig` / `AgentKnowledgeQueryConfig` / `AgentKnowledgeRetrievalConfig` / `AgentSoulKnowledgeConfig` **除自身定义外全项目零 import**（`models/agent_config_entities.py`）。
2. 运行时注入层 `core/agent_sdk/config_injection.py` 只消费 `prompt/sdk/env/tools`，**毫无 `knowledge`**。
3. `core/agent_sdk/` 全目录仅有 `node/runner_proxy.py` 一行注释碰巧含 "knowledge" 字样。

### 我们要达成的目标

用户配置「选哪几个知识库 + 检索参数」后，Agent 运行时能**真正对该集合做 RAG 检索**，并把结果注入给 Agent（作为工具或 prompt 片段）。

### 为什么现在能做（关键前提已实证）

检索执行层**在当前仓库里是活着的、完整的**，断的只是「运行时消费」。三块事实：

| 层 | 现状 | 位置 |
|---|---|---|
| 内部检索端点 | ✅ 在 | `controllers/inner_api/knowledge/retrieval.py:50` `POST /inner/api/knowledge/retrieve` |
| 检索执行 service | ✅ 在 | `services/knowledge_retrieval_inner_service.py` → `DatasetRetrieval`（`core/rag/retrieval/dataset_retrieval.py`） |
| 检索请求/响应契约 | ✅ 在且字段全量 | `services/entities/knowledge_retrieval_inner.py`（含 `retrieval.model`/`weights`/`reranking`/`metadata_filtering`） |
| 无损映射参考实现 | ✅ 在 dify-main | `o2o/dify-main/api/core/workflow/nodes/agent_v2/runtime_request_builder.py:752` `build_knowledge_layer_config` |
| 知识层运行时参考实现 | ✅ 在 dify-main（已随旧 Agent Backend 删除） | `o2o/dify-main/dify-agent/src/dify_agent/layers/knowledge/layer.py` + `client.py` |

**结论**：要做的事不是「造检索引擎」，而是**在新 Claude Agent SDK runtime 里重建一个「知识层消费者」**，复用现成内部检索端点。

---

## 二、范围（本期做 / 不做）

### 做（全量）

1. 新建 knowledge→tool 无损映射函数（参考 `build_knowledge_layer_config`，字段全量）。
2. 在 provisioning 链路（`tasks/create_agent_app_instance_task.py`）把 `knowledge.sets` 解析成知识检索工具描述符，挂进 `AGENT_RUNNER_LAUNCH_CONFIG`（工具通道已存在，见 config_injection）。
3. Agent Node 侧工具执行：接收 tool call → 调 `/inner/api/knowledge/retrieve` → 把结果格式化为模型可见文本。

全量字段覆盖：

| knowledge.sets 字段 | 本期是否落 | 说明 |
|---|---|---|
| `datasets`（限定知识库） | ✅ | 核心诉求，直接喂 `dataset_ids` |
| `retrieval.mode`（single/multiple） | ✅ | 直传 |
| `retrieval.top_k` | ✅ | 直传 |
| `retrieval.score_threshold` | ✅ | v2 默认 None→映射为 `0.0` |
| `retrieval.reranking_mode/enable/model` | ✅ | 直传（`reranking_model` rerank 模型保留注入） |
| `retrieval.weights`（向量/关键词权重） | ✅ | 进（成本中低，差一个 dataset→embedding 反查，见 §五） |
| `query.mode`（user_query/generated_query） | ✅ | 两种语义都落（见 §三） |
| `query.value`（固定查询改写） | ✅ | user_query 模式下的固定查询，落地在「急切检索」，见 §三 |
| `metadata_filtering`（mode/conditions/model） | ✅ | 直传 |
| `retrieval.model`（单路检索模型） | ❌ **不做** | 前端本无入口；原生内部端点 `retrieval.model` 字段存在但前端 `AgentKnowledgeRetrievalConfig.model` 无 composer 入口 |

### 不做

- **写入侧（indexing）**：不碰，走既有 Celery 异步链路，与本需求无关（见拓扑梳理块 B）。
- **检索引擎**：`DatasetRetrieval` 不动，纯复用。
- **knowledge_pro 插件**：不依赖、不改。已定性为「知识库管理工具」（add/list/delete chunk/document/metadata），非检索问答工具；检索走原生 `DatasetRetrieval`。（注：它确含 `retrieve_chunks` 检索工具，但参数只有 `search_method/top_k/score_threshold`，承载不了 knowledge.sets 的 rerank/weights/metadata 全量参数，故不选它作检索后端。）

---

## 三、核心设计：knowledge.sets → 知识检索工具

### 3.1 两条检索语义（对齐 dify-main 知识层）

`query.mode` 决定两个不同的运行时行为：

| mode | 行为 | 落点 |
|---|---|---|
| `generated_query` | 模型按需调用检索工具，query 由模型当场给 | 一个稳定的模型可见工具 `knowledge_base_search(set_name, query)` |
| `user_query` | 会话开始时用**预设固定 query**（`query.value`）**急切检索**，结果作为 user prompt 片段注入 | context 创建时的 eager 检索 |

这条语义直接回答了 `query.value` 的落点：它是 `user_query` 集合的「固定查询」，不是「模型改写」，所以落点是 eager 检索，不需要新建模型改写环节。

### 3.2 工具形态（generated_query 集合）

对全部 `generated_query` set 暴露**一个**统一工具 `knowledge_base_search`：

```
参数: set_name（enum 枚举所有 generated set 的 name）、query（string）
行为: 拿 set_name 找到 set → 取 dataset_ids + retrieval + metadata_filtering → 调内检索端点
```

- 工具描述把每个 set 的 `name + description` 拼进 description，供模型选 set。
- schema 由所有 generated set 动态生成（`set_name` 枚举）。

### 3.3 急切检索（user_query 集合）

对每个 `user_query` set，在 context 创建/恢复时用 `query.value` 做检索，结果拼进 user prompt：

```
Knowledge retrieval results:

Set: <set_name>
Query: <query.value>
Results:
<格式化后的检索结果>
```

- 用 config fingerprint（hash）避免 resume 时重复检索未变化的配置。
- 检索失败可分「临时不可用」（超时/429/502，降级为 observation，Agent 继续）vs「致命」（raise，快速失败）。

### 3.4 结果格式化

检索结果统一格式化为模型可见文本（对齐 dify-main `_format_observation`）：

- 空结果 → `No relevant knowledge base results were found.`
- 非空 → 编号列表，每项含 `Title / Dataset / Document / Score / Content`，内容按 `max_result_content_chars` 截断，最终按 `max_observation_chars` 截断。

---

## 四、改动文件清单（后端）

### 4.1 新增：knowledge 映射 + 桥接（API 进程）

**`api/core/agent_sdk/adapters/knowledge_bridge.py`**（仿 `dify_tool_bridge.py`）：
- `build_knowledge_layer_config(agent_soul: AgentSoulConfig) -> DifyKnowledgeBaseLayerConfig | None`（无损映射，参考 dify-main `runtime_request_builder.py:752`，字段见 §二表）。
- `resolve_knowledge_descriptors(...)`：把 knowledge sets 解析成 SD-K 可见的工具描述符（name/description/json_schema），供 Agent Node 侧挂载。

> 说明：`build_knowledge_layer_config` 是无损纯函数，放这里是为了与 `config_injection` 的「纯翻译、无副作用」保持一致；真正消费它的工具描述符解析需 DB（同 `_attach_dify_tools` 在 Worker 做的理由）。

### 4.2 改：provisioning 链路挂载（API 进程）

**`api/tasks/create_agent_app_instance_task.py`**：
- 新增 `_attach_knowledge_tools(runtime_env, app_id, tenant_id, config)`（照 `_attach_dify_tools` 写，`:125-155`）。
- 在 `resolve_provisioning_config`（`:170-171`）里紧跟 `_attach_dify_tools` 之后调用：
  ```python
  runtime_env = build_runtime_env(config=config)
  runtime_env = _attach_dify_tools(runtime_env, app_id, tenant_id, config)
  runtime_env = _attach_knowledge_tools(runtime_env, app_id, tenant_id, config)  # 新增
  ```
- 复用 `attach_dify_tool_descriptors`（config_injection `:111`）做序列化挂进 `AGENT_RUNNER_LAUNCH_CONFIG`，单开 `knowledge_tools` 字段（详见 §6.2）。

### 4.3 改：Agent Node 侧工具执行（Node 进程）

- 新增知识检索工具 invoker，复用「容器→Node `internal/tool-call`」通道（`node_dify_tool_invoker.py`），Node 侧 `_tool_call` 增加 `DATASET_RETRIEVAL` 分支（详见 §6.1 方案 A）。
- Node 侧据 `dataset_ids` + `retrieval` 调 `InnerKnowledgeRetrievalService`（API 进程内直调），把结果格式化为模型可见文本。
- `user_query` 急切检索在 context 创建/恢复钩子里执行（等效 dify-main `on_context_create`/`on_context_resume`）。

---

## 五、唯一有信息量的映射点：`weights` 的 embedding 反查

`knowledge.sets` 的 `retrieval.weights`（`AgentKnowledgeWeightedScoreConfig`）是自由 `dict`，而内部检索契约 `InnerKnowledgeRetrieveRetrievalConfig.weights` 用的是强类型 `WeightsDict`（`core/rag/data_post_processor/data_post_processor.py:33`），要求 `vector_setting` 带 `embedding_provider_name` / `embedding_model_name`。

- **反查**：映射时按 `dataset_id` 从 `Dataset.embedding_model`（或 dataset 定义）反查 embedding 的 provider/name，填进 `vector_setting`。
- 若某 set 的 dataset 无 embedding（纯 keyword），`vector_setting` 置空、仅 `keyword_setting.keyword_weight`。

这是唯一需要额外逻辑的字段，其余全部直传/重命名。

---

## 六、已实证的关键决策（补齐细节）

### 6.1 工具执行通道与认证（实证：`core/agent_sdk/adapters/node_dify_tool_invoker.py` + `node/http_surface.py`）

知识检索工具**不复用**「容器侧裸调内检索端点」，而是复用现有「容器→Node 工具执行」通道：

1. 容器侧 `NodeDifyToolInvoker.__call__` **只发 `app_id`（不发 tenant_id）**，POST 到 `nodes/apps/{app_id}/roles/{runtime_role}/internal/tool-call`，头带 `Authorization: Bearer {runner_token}`（`node_dify_tool_invoker.py:40-56`）。
2. Node 侧 `_tool_call`（`node/http_surface.py:547`）先 `_resolve_tenant_id_from_app(key.app_id)` 从可信 `apps` 表重查 tenant（`api-tenant-boundary`，不信任调用方传 tenant），再用 `ToolManager.get_agent_tool_runtime(...)` 解析工具并 `invoke`。

**结论**：知识检索工具的 invoker 有两种挂法，任选其一：

- **方案 A（推荐，对齐架构）**：给知识检索新增一个 `ToolProviderType.DATASET_RETRIEVAL` 分支的 tool-call 处理，让 Node 侧 `_tool_call` 能识别「知识检索工具」描述符 → 调内检索 service，而不是走 `ToolManager`。这要求容器侧 descriptor 带上 `provider_type=DATASET_RETRIEVAL` + `dataset_ids` + `retrieval`，Node 侧据此调 `InnerKnowledgeRetrievalService`（它已在 API 进程内，可直接调，无需再走 HTTP 端点）。
- **方案 B**：Node 侧直接 HTTP 调 `POST /inner/api/knowledge/retrieve`，头带 `X-Inner-Api-Key`。

**认证 key**：内检索端点用 `@plugin_inner_api_only`（`controllers/inner_api/wraps.py:84`），校验 `X-Inner-Api-Key == dify_config.INNER_API_KEY_FOR_PLUGIN`（**不是** `INNER_API_KEY`）。若选方案 B，Node 需要注入 `INNER_API_KEY_FOR_PLUGIN` 作为调用凭证；若选方案 A，则 Node 在 API 进程内直接调 `InnerKnowledgeRetrievalService`，天然不需额外 key。

### 6.2 挂载通道（已定）

knowledge 工具**单开 `knowledge_tools` 字段**挂进 `AGENT_RUNNER_LAUNCH_CONFIG`，与 `dify_tools` 平行，理由：

- knowledge 的模型可见工具名固定是 `knowledge_base_search`、参数是 `set_name`（枚举），与四类通用工具（`mcp__dify_tools__{name}`）语义和 schema 完全不同，混进 `dify_tools` 会让 `resolve_dify_tool_descriptors` 的「按 provider 展开」逻辑失效。
- `user_query` 的 eager 检索还需要独立的 config 字段（`user_query` sets 列表），也要挂在 launch config 里（类似 `knowledge_tools` + `eager_knowledge_queries` 两个子字段）。

---

## 七、验证

1. **单元测试**：`knowledge_bridge.build_knowledge_layer_config` 对 full→empty、多 set、各类 retrieval 参数的无损映射；`_attach_knowledge_tools` 挂载到 `AGENT_RUNNER_LAUNCH_CONFIG` 的断言。
2. **端到端**：本地起全套（middleware + API + worker + agent-node + web），建一个含文档的知识库 → Agent 配置里选中该库 + 配 top_k/rerank → 发起会话问一个该库能答的问题 → 断言 Agent 答复里出现知识库内容（检索结果已注入 / 工具被调用）。
3. **多租户边界**：跨租户 dataset_id 会被 `_validate_datasets`（`knowledge_retrieval_inner_service.py:82`）拒绝，端到端验证用 A 租户 agent 检索 B 租户知识库时返回空/拒绝。
4. **损降级**：关闭内检索端点或临时超时，验证 `generated_query` 工具返回「暂时不可用」observation 而非抛错崩溃。

---

## 八、关键参考代码位置

| 用途 | 位置 |
|---|---|
| 无损映射参考 | `o2o/dify-main/api/core/workflow/nodes/agent_v2/runtime_request_builder.py:752` |
| 知识层运行时参考 | `o2o/dify-main/dify-agent/src/dify_agent/layers/knowledge/layer.py`（工具 + eager） |
| 知识层客户端参考 | `o2o/dify-main/dify-agent/src/dify_agent/layers/knowledge/client.py`（内检索端点调用 + 错误归一化） |
| 检索执行（复用） | `api/services/knowledge_retrieval_inner_service.py` + `api/core/rag/retrieval/dataset_retrieval.py` |
| 内部契约（复用） | `api/services/entities/knowledge_retrieval_inner.py` |
| 工具桥挂载模式（仿写） | `api/core/agent_sdk/adapters/dify_tool_bridge.py` + `api/tasks/create_agent_app_instance_task.py:125-171` |
| 工具执行模式（仿写） | `api/core/agent_sdk/adapters/node_dify_tool_invoker.py` |