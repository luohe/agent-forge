# Agent 工具接入（SDK 内置工具治理 + Dify 平台工具桥接）

> 状态: 草稿 | 日期: 2026-09-01

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)（第二期 · 能力扩展）
- 需求来源（拆出）: [agent-config-injection](./agent-config-injection.md)（其范围明确将「Dify 工具桥接」列为独立后续工程，见该文档第 43 行）
- 相关需求: [agent-permission-hitl](./agent-permission-hitl.md)（工具放行/拦截依赖 permission + HITL 反向通道）、[agent-workspace-files](./agent-workspace-files.md)（文件类工具能力承接）
- PRD: 待创建 [agent-tool-bridge](../02-PRD/agent-tool-bridge.md)
- TRD: 待创建（技术路线交由 TRD 探索对比后确定）

---

## 一句话

让容器化的 Claude Agent 运行时既能**受控地使用 Claude Agent SDK 的内置工具**（Read/Write/Bash/Grep 等 22 个），又能**调用 Dify 平台自己的工具**（MCP、内置工具、自定义 API 工具、插件工具），并在多租户边界内完成凭证解析与权限放行。

## 优先级

**P1（第二期能力扩展）**——`agent-config-injection` 第一刀只注入了工具白名单字符串，Dify 工具桥接被显式推迟为「独立后续工程」；本需求承接该缺口。不是删旧链的硬前置，但是「容器化 agent 具备真实工具能力」的必要一步。

## 背景（实证）

### 现状一：SDK 内置工具只有一个字符串白名单，无治理

`api/core/agent_sdk/config_injection.py:99-108` 的 `build_launch_options_config` 把 `AgentSoulConfig.sdk.allowed_tools` 原样透传为一个 `list[str]`；空列表回退到「平台完整 Claude Code 工具集」（同文件 :59-60 注释）。也就是说：

- 内置工具（Read/Write/Edit/Bash/Grep/WebSearch/Agent 等，共 22 个，来源 `docs/action/API文档/python.md` 的 Tool Input/Output Types 章节）**没有前端可勾选、后端可校验的治理面**——白名单是什么全凭上游塞进来的字符串。
- `can_use_tool`（HITL 权限回调）在 `config_injection.py:23` 被明确标注为「未做」，容器仍硬编码 `bypassPermissions`，高危工具（Bash/Write）无拦截。

### 现状二：Dify 原生工具体系完整，但与 agent_sdk 零接入

Dify 侧工具体系是保留基座（实证，路径相对 `api/`）：

- 工具类型枚举 `ToolProviderType`（`core/tools/entities/tool_entities.py:65-76`）：`BUILT_IN`、`API`、`WORKFLOW`、`MCP`、`PLUGIN`、`DATASET_RETRIEVAL`。
- 核心抽象 `Tool(ABC)`（`core/tools/__base/tool.py:22`），`invoke(...) -> Generator[ToolInvokeMessage]`（:49-86）；Provider 基类 `ToolProviderController`（`__base/tool_provider.py:14`）。
- 注册/发现中枢 `ToolManager`（`core/tools/tool_manager.py`），执行封装 `ToolEngine`（`core/tools/tool_engine.py:42`，`agent_invoke`/`generic_invoke`）。
- 多租户凭证：全部按 `tenant_id` 隔离并从 DB 重建（`tool_manager.get_tool_runtime` :224-245），凭证 AES 加密（`core/tools/utils/encryption.py:21`）；DB 模型见 `models/tools.py`（`BuiltinToolProvider`/`ApiToolProvider`/`WorkflowToolProvider`/`MCPToolProvider`）。

但接入侧是空白：**`api/core/agent_sdk/` 全目录 grep 无任何 `ToolManager`/`ToolEngine`/`core.tools` 引用**，也无 MCP server 注入代码。`event_translator.py` 只翻译 SDK 侧的 `tool_use`/`tool_result` 事件，不涉及 Dify 工具。

### 已迁移剥离的部分（避免误判范围）

- 内置 provider 实现目录 `core/tools/builtin_tool/providers/` **已清空**（仅剩 `_positions.py`）——内置工具的具体 provider 已被迁移移除，桥接「内置工具」需先确认其现在从何加载（疑似走插件化）。
- `core/tools/workflow_as_tool/` **目录不存在**，旧 agent runner `core/agent/` **已删除**——workflow-as-tool 不在本次范围。
- 数据集检索 `DATASET_RETRIEVAL` 归属 RAG 检索工具，config-injection ADR 已单列为「RAG 检索工具」后续工程，本需求**不含**。

## 范围（待 PRD 收敛）

**做（本次目标）**：
- **内置工具治理**：把 22 个 SDK 内置工具做成前端可勾选、后端可校验的白名单（含默认集、危险工具标注），落到 `AgentSoulConfig.sdk.allowed_tools` 的产生与校验链路。
- **Dify 工具桥接**：让容器内 Claude 能调用四类 Dify 平台工具——MCP 工具、内置工具、自定义 API 工具、插件工具；桥接须复用 `ToolManager`/`ToolEngine` 的多租户凭证解析，不在容器/SDK 侧承担最终鉴权。

**交给 TRD 探索决定（初步方向未定）**：
- 技术路线二选一或混合：①统一走 MCP 网关（把选中的 Dify 工具包装成 MCP server 暴露给容器 SDK，符合能力层用 MCP 的目标形态）；②用 SDK `@tool` + `create_sdk_mcp_server` 进程内适配，容器回调 Dify 后端执行。两条路线的多租户隔离、网络出口、凭证传递、执行时序须在 TRD 逐条对比。

**明确不做（本次）**：
- workflow-as-tool（目录已移除）、RAG 检索工具（单列后续工程）、agent 密钥库、cli_tools 自动安装。
- 工具级 HITL 审批 UI 的完整实现——依赖 [agent-permission-hitl](./agent-permission-hitl.md) 的反向通道，本需求只对齐接口，不重复实现。

## 退出条件

- 前端可为一个 agent 勾选/管理其内置工具白名单，后端在配置产生与注入链路校验该白名单（非法/危险工具有明确处理）。
- 容器内 Claude Agent 能实际调用至少一类 Dify 平台工具（以 TRD 选定的第一批为准），且工具执行走 Dify 多租户凭证解析，A 租户不可用到 B 租户的凭证。
- 工具调用的 SDK 事件（`tool_use`/`tool_result`）能被现有 `event_translator` 正确翻译并流式回传。
- 技术路线选型有 ADR 记录，遗留的工具级 HITL 缺口与 [agent-permission-hitl](./agent-permission-hitl.md) 的边界划清。

## 待澄清问题（进入 PRD 前）

1. 「内置工具」provider 目录已空，其现在实际从哪加载（插件化？）——决定它属于「Dify 内置工具桥接」还是「插件工具桥接」。
2. 第一批桥接工具优先级：MCP（SDK 原生支持、成本最低）是否作为最先落地的一类？
3. 内置工具白名单是「agent 级」还是「租户级默认 + agent 级覆盖」两层？
