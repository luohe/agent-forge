# Agent 工具接入（伞需求：SDK 内置工具治理 + Dify 平台工具桥接）

> 状态: 已完成 | 日期: 2026-10-14

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)（阶段 E · 能力扩展）
- 需求来源（拆出）: [agent-config-injection](./agent-config-injection.md)（其范围明确将「Dify 工具桥接」列为独立后续工程，见该文档第 44 行）
- **拆分子需求（2026-09-01）**：
  - [agent-builtin-tool-governance](./agent-builtin-tool-governance.md) — SDK 内置工具白名单治理（补齐后端校验 + 危险工具口径）
  - [agent-tool-bridge-mcp](./agent-tool-bridge-mcp.md) — Dify 工具桥接框架 + MCP 首批落地
  - [agent-tool-bridge-native](./agent-tool-bridge-native.md) — Dify 内置 / 自定义 API / 插件工具桥接（进程内适配）
- 相关需求: [agent-permission-hitl](./agent-permission-hitl.md)（工具放行/拦截依赖 permission + HITL 反向通道）、[agent-workspace-files](./agent-workspace-files.md)（文件类工具能力承接）
- PRD / TRD: 各子需求分别创建（技术路线交由 bridge 子需求的 TRD 探索对比后确定）

---

## 一句话

让容器化的 Claude Agent 运行时既能**受控地使用 Claude Agent SDK 的内置工具**，又能**调用 Dify 平台自己的工具**（MCP、内置工具、自定义 API 工具、插件工具），并在多租户边界内完成凭证解析与权限放行。

## 优先级

**P1（阶段 E 能力扩展）**——`agent-config-injection` 第一刀只注入了工具白名单字符串，Dify 工具桥接被显式推迟为「独立后续工程」；本伞需求承接该缺口。不是删旧链的硬前置，但是「容器化 agent 具备真实工具能力」的必要一步。

## 本文档的角色

本文档是**伞需求（主题聚合入口）**，只负责：给出整体背景实证、划定总范围、把工作拆成三个可独立推进的子需求。具体的用户故事、验收标准、技术路线各自落到子需求的 PRD/TRD。

拆分依据（2026-09-01 与需求方对齐）：按「内置工具治理」独立、「Dify 桥接」按技术分界拆两刀——MCP（SDK 原生支持、成本最低）先打通桥接框架 + 首批；内置/自定义 API/插件三类共用进程内适配层，作为第二批。

## 背景（实证）

### 现状一：SDK 内置工具白名单已有前端勾选，但后端零校验

> ⚠️ 时效修正（2026-09-01）：本需求入池当天早些时候（commit `f58cb49e`）已为 agent composer 加入内置工具白名单 UI。以下为核对后的准确现状，替代早期草稿「没有前端可勾选的治理面」的说法。

- **前端已部分落地**：`web/features/agent-v2/agent-composer/orchestrate/advanced/tool-whitelist.tsx` 提供勾选 UI，`web/features/agent-v2/agent-composer/builtin-tools.ts` 定义本地 `BUILTIN_TOOLS` 常量并对 `Bash`/`Write` 标注 `dangerous`。
- **工具集实际为 7 个，非 22 个**：前端 `builtin-tools.ts` 与后端 `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:61` 的 `ALL_TOOLS` 均为 `("Read", "Write", "Edit", "Grep", "Glob", "Bash", "WebSearch")`。早期草稿引用 `docs/action/API文档/python.md` 的「22 个」是 SDK 全量能力，与本平台当前实际暴露集合不一致——治理需先统一口径。
- **后端无合法性/危险性校验**：`config_injection.py:99-108` 的 `build_launch_options_config` 把 `AgentSoulConfig.sdk.allowed_tools` 原样透传为 `list[str]`（空列表回退到完整集）；`adapter.py:110-113` 直接把 `allowed_tools` 拼进 `--allowedTools`。非法工具名 / 危险工具**在后端无任何拦截或告警**——「后端可校验」这一诉求仍然成立，是治理子需求的核心缺口。
- **HITL 未做**：`can_use_tool`（工具审批回调）在 `config_injection.py:22-23` 明确标注因缺 HITL 反向通道而保留 `bypassPermissions`，高危工具无运行时拦截——归属 [agent-permission-hitl](./agent-permission-hitl.md)，本伞需求不重复。

### 现状二：Dify 原生工具体系完整，但与 agent_sdk 零接入

Dify 侧工具体系是保留基座（实证，路径相对 `api/`）：

- 工具类型枚举 `ToolProviderType`（`core/tools/entities/tool_entities.py:65-76`）：`BUILT_IN`、`API`、`WORKFLOW`、`MCP`、`PLUGIN`、`DATASET_RETRIEVAL`。
- 核心抽象 `Tool(ABC)`（`core/tools/__base/tool.py:22`），`invoke(...) -> Generator[ToolInvokeMessage]`（:49）；Provider 基类 `ToolProviderController`（`__base/tool_provider.py:14`）。
- 注册/发现中枢 `ToolManager`（`core/tools/tool_manager.py`），执行封装 `ToolEngine`（`core/tools/tool_engine.py:42`）。
- 多租户凭证：全部按 `tenant_id` 隔离并从 DB 重建（`tool_manager.get_tool_runtime` :176-325，全程 `tenant_id` 贯穿），凭证 AES 加密（`core/tools/utils/encryption.py:21`）；DB 模型见 `models/tools.py`。

但接入侧是空白：**`api/core/agent_sdk/` 全目录 grep `ToolManager`/`ToolEngine`/`core.tools` 命中 0 处**，也无 MCP server 注入代码。`event_translator.py` 只翻译 SDK 侧的 `tool_use`/`tool_result` 事件，不涉及 Dify 工具。

### 已迁移剥离的部分（避免误判范围）

- 内置 provider 实现目录 `core/tools/builtin_tool/providers/` **已清空**（仅剩 `__init__.py` + `_positions.py`）——内置工具的具体 provider 已被迁移移除，桥接「内置工具」需先确认其现在从何加载（疑似走插件化）。归属 [agent-tool-bridge-native](./agent-tool-bridge-native.md) 的待核实项。
- `core/tools/workflow_as_tool/` **目录不存在**，旧 agent runner `core/agent/` **已删除**——workflow-as-tool 不在本次范围，且无后续需求。
- 数据集检索 `DATASET_RETRIEVAL` 归属 RAG 检索工具，已单列为独立后续工程（见「不做」）。

## 总范围（分配到子需求）

**做（拆为三个子需求）**：

| 子需求 | 范围 | 定位 |
|---|---|---|
| [agent-builtin-tool-governance](./agent-builtin-tool-governance.md) | 7 个 SDK 内置工具的白名单治理：统一前后端口径、补齐后端合法性/危险性校验、默认集与危险标注对齐 | 前端已部分落地，补后端缺口 |
| [agent-tool-bridge-mcp](./agent-tool-bridge-mcp.md) | Dify 工具桥接**框架**（复用 `ToolManager`/`ToolEngine` 多租户凭证）+ **MCP 工具**首批落地 | 桥接地基，SDK 原生支持成本最低 |
| [agent-tool-bridge-native](./agent-tool-bridge-native.md) | Dify **内置 / 自定义 API / 插件**三类工具桥接（进程内适配层，容器回调后端执行） | 复用框架，第二批 |

**明确不做（本伞需求及子需求边界）**：
- workflow-as-tool（目录已移除，无后续需求）。
- RAG 检索工具（`DATASET_RETRIEVAL`）→ 已拆 [agent-rag-retrieval-tool](./agent-rag-retrieval-tool.md)。
- agent 密钥库 → 已拆 [agent-secret-store](./agent-secret-store.md)。
- cli_tools 自动安装 → 已拆 [agent-cli-tools-provisioning](./agent-cli-tools-provisioning.md)。
- 工具级 HITL 审批 UI 完整实现 → 归属 [agent-permission-hitl](./agent-permission-hitl.md)，子需求只对齐接口。

## 伞需求级退出条件

- 三个子需求的 PRD/TRD 均已建立并各自收敛边界。
- 内置工具治理落地：前后端口径统一、后端对非法/危险工具有明确处理。
- 至少一类 Dify 平台工具（以 MCP 子需求为准）能在容器内被实际调用，走 Dify 多租户凭证解析，A 租户不可用到 B 租户凭证。
- 工具调用的 SDK 事件（`tool_use`/`tool_result`）能被现有 `event_translator` 正确翻译并流式回传。
- 桥接技术路线选型有 ADR 记录，遗留的工具级 HITL 缺口与 [agent-permission-hitl](./agent-permission-hitl.md) 边界划清。

## 待澄清问题（已分配到子需求，逐项推进时沟通）

- 「内置工具」provider 目录已空，现在实际从哪加载（插件化？）→ [agent-tool-bridge-native](./agent-tool-bridge-native.md)。
- 第一批桥接工具是否以 MCP 为最先落地 → [agent-tool-bridge-mcp](./agent-tool-bridge-mcp.md)（已按此拆分，进入 PRD 时确认）。
- 内置工具白名单是「agent 级」还是「租户级默认 + agent 级覆盖」两层 → [agent-builtin-tool-governance](./agent-builtin-tool-governance.md)。
- 工具集口径对齐到 7 个还是演进到 SDK 更大集合 → [agent-builtin-tool-governance](./agent-builtin-tool-governance.md)。
