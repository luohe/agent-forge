# Agent RAG 检索工具（知识库包装成检索工具/MCP）

> 状态: 已完成 | 优先级: 待定（第一刀后续工程） | 日期: 2026-10-14 | 口径: 一期检索接入已验收。索引执行体替换仍见决策记录，不阻塞本需求关单

## 关联文档

- 需求来源: [agent-config-injection](./agent-config-injection.md)（第一刀「独立后续工程」之一）
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（决策 18 — knowledge.sets/RAG）
- 相关需求: [agent-tool-bridge](./agent-tool-bridge.md)（工具桥接伞需求；RAG 检索工具与之同批规划但单列，不在其范围内）
- 架构梳理: [Agent RAG 知识库编排层现状梳理](../04-架构设计/agent-rag-retrieval-tool-topology.md)（编排能力清单 + 接入缺口，2026-10-08）
- 参考材料: [知识库录入的两种方式](../04-架构设计/agent-rag-retrieval-tool-ingestion.md)（上游普通库与 RAG Pipeline 的录入交互、数据落点和执行链路，2026-10-10）
- 决策记录: [普通库索引编排迁入](../10-决策记录/agent-rag-retrieval-tool-indexing.md)（迁 `DocumentIndexingService`，前端不改，不影响 Pipeline；向量配额、索引用量、失败原因转写不迁；实现未开始）

---

## 一句话

把 Dify 知识库（`knowledge.sets`）包装成 Claude Agent 可调用的**检索工具**（或 MCP），让容器化 agent 能对租户知识库做 RAG 检索。

## 优先级

**待做（后续工程）**——ADR 决策 18 明确「RAG 要做」，但形态待定；归工具桥接同批规划，因与 `DATASET_RETRIEVAL` 检索链路强相关而单列，不塞进 [agent-tool-bridge](./agent-tool-bridge.md) 的四类工具桥接。

## 背景（实证，路径相对 `api/`）

- `DATASET_RETRIEVAL` 是 `ToolProviderType` 的独立枚举（`core/tools/entities/tool_entities.py:75`），在 `tool_manager.py:359`、`:1002` 有专门分支。
- 检索工具实现已存在：`core/tools/utils/dataset_retriever_tool.py:24` 的 `DatasetRetrieverTool(Tool)`，依赖 `core/rag/retrieval/dataset_retrieval.py` 的 `DatasetRetrieval`。
- ADR 决策 18 结论：「RAG 要做，形态=知识库包装成检索工具/MCP；归 12 批次，后续工程」。

## 范围（待 PRD 收敛）

- **做**：确定 RAG 接入 agent 的形态（检索工具 vs MCP），复用现有 `DatasetRetrieverTool` 与多租户知识库隔离。
- **待定**：形态选型（检索工具直接注入 / 包装成 MCP 走桥接框架）——与 [agent-tool-bridge-mcp](./agent-tool-bridge-mcp.md) 的框架选型结果关联。

## 待澄清问题（启动时）

1. 形态：独立检索工具，还是复用 [agent-tool-bridge-mcp](./agent-tool-bridge-mcp.md) 的 MCP 桥接框架把知识库包装成 MCP？
2. agent 配置侧「选哪些知识库可用」的数据落点（`AgentSoulConfig.knowledge.sets` 当前形态）。
3. 检索参数（top_k / score 阈值 / 重排）是 agent 级配置还是沿用知识库默认。
