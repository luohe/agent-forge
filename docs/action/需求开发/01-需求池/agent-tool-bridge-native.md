# Agent Dify 内置/自定义API/插件工具桥接（进程内适配）

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- 伞需求: [agent-tool-bridge](./agent-tool-bridge.md)（本需求为其拆分子需求之一）
- 前置子需求: [agent-tool-bridge-mcp](./agent-tool-bridge-mcp.md)（**本需求复用其建立的桥接框架地基**，须在其后推进）
- 相关需求: [agent-permission-hitl](./agent-permission-hitl.md)（工具放行/拦截反向通道，本需求只对齐接口）

---

## 一句话

在 [agent-tool-bridge-mcp](./agent-tool-bridge-mcp.md) 建成的桥接框架上，接入 Dify 的**内置工具、自定义 API 工具、插件工具**三类：让容器内 Claude 能调用它们，执行统一走 `ToolManager`/`ToolEngine` 的多租户凭证解析。

## 优先级

**P1（排在 MCP 子需求之后）**——这三类不像 MCP 有 SDK 原生 `mcp_servers` 支持，需走进程内适配（`@tool` + `create_sdk_mcp_server`，容器回调 Dify 后端执行），因此依赖 MCP 子需求先把桥接框架和路线选型定下来。

## 拆分背景

伞需求按技术分界把 Dify 工具桥接拆两刀。MCP 走 SDK 原生路径先行；内置/自定义API/插件三类共享「进程内适配 + 回调后端」的技术形态，合为一个子需求，复用 MCP 子需求的框架，避免框架地基被重复描述三遍。

## 背景（实证，路径相对 `api/`）

### 三类 provider 均在保留基座

- 内置：`BuiltinToolProvider`（`models/tools.py:74`）+ `BuiltinToolProviderController`（`core/tools/builtin_tool/provider.py:22`）。
- 自定义 API：`ApiToolProvider`（`models/tools.py:135`）+ `ApiToolProviderController`（`core/tools/custom_tool/provider.py:27`）。
- 插件：`PluginToolProviderController`（`core/tools/plugin_tool/provider.py:11`），**继承自 `BuiltinToolProviderController`**。
- 三类统一经 `ToolManager.get_tool_runtime`（`tool_manager.py:176-325`）按 `tenant_id` 重建，凭证 AES 加密。

### 「内置工具从哪加载」的关键线索

伞需求的待核实项——内置 provider 实现目录 `core/tools/builtin_tool/providers/` 已清空（仅剩 `__init__.py` + `_positions.py`）。本次核对发现 `PluginToolProviderController` **继承** `BuiltinToolProviderController`，且 `tool_manager.py` 同时导入两者并有 `_builtin_providers_loaded` 懒加载锁——**强线索：内置工具现已插件化加载**。这直接影响本需求边界：若内置工具本质是插件，则「内置桥接」与「插件桥接」可能是同一条路径，需在 PRD 前定论。

## 范围

### 做

- 在 MCP 子需求的桥接框架上，接入三类 Dify 工具（内置 / 自定义 API / 插件），让容器内 Claude 能调用。
- 执行统一走 `ToolManager`/`ToolEngine` 多租户凭证解析，容器侧不承担最终鉴权，A 租户不可用到 B 租户凭证。
- 三类工具的 `tool_use`/`tool_result` 事件经 `event_translator` 正确翻译并流式回传。
- agent 配置侧「选哪些工具可用」的数据落点与 MCP 子需求保持一致的模型形态。

### 不做

- 桥接框架地基本身（由 [agent-tool-bridge-mcp](./agent-tool-bridge-mcp.md) 建立，本需求复用不重建）。
- MCP 工具（前置子需求已做）。
- 工具级 HITL 审批 UI → [agent-permission-hitl](./agent-permission-hitl.md)。
- workflow-as-tool（目录已删）、RAG 检索、密钥库、cli_tools（见伞需求「不做」各自子需求）。

## 退出条件

- 容器内 Claude 能实际调用内置 / 自定义 API / 插件三类中至少确认落地的类别（第一批以 PRD 定论为准）。
- 三类工具执行走 Dify 多租户凭证解析，跨租户隔离有验证。
- 复用 MCP 子需求框架，未重复造桥接地基（有复用记录）。
- 「内置工具是否即插件工具」有明确定论并反映到实现边界。

## 待澄清问题（进入 PRD 前）

1. **内置工具 provider 目录已空，现在实际从哪加载（插件化？）**——本次核对发现 `PluginToolProviderController` 继承 `BuiltinToolProviderController`，疑似已插件化；需确认「内置桥接」是否就是「插件桥接」的子集，决定三类是否可合并为两类推进。（来自伞需求，本需求承接）
2. 三类的落地顺序与第一批范围：插件（若与内置同源）优先，还是自定义 API 优先？—— 已定：**首期覆盖全部 provider 类型（builtin/api/plugin/mcp），统一走 `get_agent_tool_runtime`**，见 [ADR](#相关决策)。
3. 自定义 API 工具的网络出口：容器回调 Dify 后端执行时，出口 IP / 超时 / 重试策略是否复用 Dify 现有 `ToolEngine` 约束？
4. 进程内适配（`@tool` 回调）下，工具 schema（参数定义）如何从 Dify `ToolProviderController` 的 entity 映射到 SDK `@tool` 的参数声明？—— 已定：**用 `tool.get_llm_parameters_json_schema()`（仅 LLM 可见参数）**，见同 ADR。

## 相关决策

- [ADR: Dify 工具桥接通道选型（Route ② 进程内 `@tool` + 凭证隔离 + 全部类型 + schema 映射）](../10-决策记录/agent-tool-bridge-decisions.md)（含决策 0 修正：`@tool` 回调在容器内，执行回传 Node）
- [PRD: Agent Dify 工具桥接](../02-PRD/agent-tool-bridge.md)
- [TRD: Agent Dify 工具桥接 — 后端](../03-TRD/agent-tool-bridge-backend.md)
