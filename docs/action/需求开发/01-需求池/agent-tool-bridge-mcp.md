# Agent Dify 工具桥接框架 + MCP 首批落地

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- 伞需求: [agent-tool-bridge](./agent-tool-bridge.md)（本需求为其拆分子需求之一）
- 后续子需求: [agent-tool-bridge-native](./agent-tool-bridge-native.md)（内置/自定义API/插件三类，复用本需求建立的桥接框架）
- 相关需求: [agent-permission-hitl](./agent-permission-hitl.md)（工具放行/拦截反向通道，本需求只对齐接口）
- SDK 参考: `.claude/source/claude-agent-sdk/python-sdk-cheatsheet.md`（`mcp_servers` / `create_sdk_mcp_server` / `strict_mcp_config`）

---

## 一句话

打通「Dify 平台工具 → 容器化 Claude 运行时」的**桥接框架地基**，并以 **MCP 工具**作为第一批落地：让容器内 Claude 能调用租户已配置的 MCP 工具，执行走 Dify 多租户凭证解析，容器侧不承担最终鉴权。

## 优先级

**P1**——伞需求 [agent-tool-bridge](./agent-tool-bridge.md) 的桥接地基。MCP 是 SDK 原生支持的路径（`ClaudeAgentOptions.mcp_servers`），桥接成本最低，适合作为框架验证的首批；框架建成后 [agent-tool-bridge-native](./agent-tool-bridge-native.md) 复用。

## 拆分背景

Dify 工具桥接被 `agent-config-injection` 显式推迟为「独立后续工程」。伞需求按技术分界把桥接拆两刀：MCP 走 SDK 原生 `mcp_servers`，与内置/自定义API/插件的进程内适配路径不同，故先独立打通框架 + MCP，再由 native 子需求承接其余三类。

## 背景（实证，路径相对 `api/`）

### Dify MCP 侧能力完整

- DB 模型 `MCPToolProvider`（`models/tools.py:300`），按 `tenant_id` 隔离。
- Provider 控制器 `MCPToolProviderController`（`core/tools/mcp_tool/provider.py:21`），工具实现 `MCPTool`（`core/tools/mcp_tool/tool.py:38`）。
- 统一经 `ToolManager.get_tool_runtime`（`core/tools/tool_manager.py:176-325`）按 `tenant_id` 重建 runtime，凭证 AES 加密。

### SDK 侧 MCP 注入接口可用

- `ClaudeAgentOptions.mcp_servers` 接受 MCP server config（stdio / SSE / HTTP）或 config path。
- `create_sdk_mcp_server()` 可建**进程内** MCP server，把 `@tool` 装饰的函数暴露给 SDK。
- `strict_mcp_config` 可限定只用传入的 MCP 配置，忽略项目/用户/插件/connector——多租户下防止越权读到宿主配置的关键开关。

### 接入侧空白

`api/core/agent_sdk/` 全目录无 `ToolManager`/`ToolEngine`/`core.tools`/MCP 注入引用（伞需求已实证）。本需求从零建立桥接层。

## 范围

### 做

- **桥接框架地基**（后续 native 子需求复用）：
  - 在 `agent_sdk` 侧建立「选中的 Dify 工具 → SDK 可用工具」的注入层。
  - 凭证解析必须复用 `ToolManager`/`ToolEngine` 的多租户链路，**容器/SDK 侧不承担最终鉴权**——A 租户容器不可解析到 B 租户凭证。
  - 明确网络出口、凭证传递、执行时序的边界。
- **MCP 首批落地**：让容器内 Claude 能调用租户已配置的 MCP 工具；MCP 工具调用的 `tool_use`/`tool_result` 事件经现有 `event_translator` 正确翻译并流式回传。
- **技术路线选型 ADR**：两条路线逐条对比后定选型——
  - 路线①：把选中的 Dify 工具包装成 MCP server 暴露给容器 SDK（符合能力层用 MCP 的目标形态）。
  - 路线②：用 SDK `@tool` + `create_sdk_mcp_server` 进程内适配，容器回调 Dify 后端执行。
  - 对比维度：多租户隔离、网络出口、凭证传递、执行时序、与 native 三类的框架复用度。

### 不做

- 内置 / 自定义 API / 插件三类桥接 → [agent-tool-bridge-native](./agent-tool-bridge-native.md)（复用本框架）。
- 工具级 HITL 审批 UI → [agent-permission-hitl](./agent-permission-hitl.md)，本需求只对齐接口。
- RAG 检索 / 密钥库 / cli_tools（见伞需求「不做」各自子需求）。

## 退出条件

- 容器内 Claude 能实际调用至少一个租户已配置的 MCP 工具。
- 工具执行走 Dify 多租户凭证解析，A 租户不可用到 B 租户凭证（有隔离验证）。
- MCP 工具的 SDK 事件被 `event_translator` 正确翻译并流式回传。
- 桥接框架抽象清晰，native 子需求可直接复用（框架/首批解耦有记录）。
- 技术路线选型有 ADR，两条路线的多租户/出口/凭证/时序对比逐条落档。

## 待澄清问题（进入 PRD/TRD 前）

1. MCP 作为第一批落地——是否确认（伞需求已按此拆分，PRD 阶段最终确认）。
2. ~~路线①（MCP 网关包装）vs 路线②（进程内 `@tool` 回调）~~ → **已定：Route ②（进程内 `@tool` + `create_sdk_mcp_server`），统一一条路线**，见 [ADR：Dify 工具桥接通道选型](../10-决策记录/agent-tool-bridge-decisions.md)。
3. `strict_mcp_config` 是否强制开启以杜绝容器读到宿主 MCP 配置？→ **已定：强制 `True`**，见同 ADR「凭证与多租户边界」。
4. 租户 MCP 配置的选择粒度：agent 配置时选「哪些 MCP provider 可用」的数据落点（`AgentSoulConfig` 是否需扩字段）。

## 相关决策

- [ADR: Dify 工具桥接通道选型（Route ② 进程内 `@tool` + 凭证隔离 + 全部类型）](../10-决策记录/agent-tool-bridge-decisions.md)（含决策 0 修正：`@tool` 回调在容器内，执行回传 Node）
- [PRD: Agent Dify 工具桥接](../02-PRD/agent-tool-bridge.md)
- [TRD: Agent Dify 工具桥接 — 后端](../03-TRD/agent-tool-bridge-backend.md)
