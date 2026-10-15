# Agent 完整配置接入运行时 — 规划路线图

> 状态: 已完成 | 优先级: P1（分阶段，跨多期） | 日期: 2026-10-14 | 口径: 总伞关单，未完成子项单独跟进
>
> 本 roadmap 是总伞需求 [agent-config-runtime](../01-需求池/agent-config-runtime.md) 的分阶段主视图。承接第一刀 [agent-config-injection](../01-需求池/agent-config-injection.md)（已收尾，只接了 5 项）之后**所有"定义了但未接入"的配置面**。工作量大、跨多期，故独立成 roadmap 而非并入主 roadmap 一个分区。

## 关联文档

- 总体路线: [AgentForge 开发路线图](./roadmap.md)（本 roadmap 收敛其 §63 permission-hitl + §73 工具接入全家 + §90 后续工程三处散点）
- 总伞需求入口: [agent-config-runtime](../01-需求池/agent-config-runtime.md)
- 前置基线（第一刀）: [agent-config-injection](../02-PRD/agent-config-injection.md)
- 前置决策（24 项逐项取舍）: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- 格式范本: [claude-agent-sdk-client-migration-roadmap](./claude-agent-sdk-client-migration-roadmap.md)

## 1. 目标

让编辑者在配置页设置的**整个 Agent 身份**真正穿过 `ensure` 注入容器内 Claude Agent SDK 运行时并生效，消除"配置模型设计面 ≫ 实现接入面"的系统性缺口——即消除 `AgentSoulConfig` 里"配了不生效、被静默丢弃"的字段（除决策明确"不做"项外）。

第一刀已打通最小可用链路（人设 + 工具白名单 + 轮次 + 努力度 + 模型 + 租户凭证）并作为删旧链前置就绪。本 roadmap 接续其后的完整配置面，按配置领域拆成可独立推进的子需求，按依赖关系分期交付。

## 2. 范围

### 包含（8 条"字段接入"实体，均已在需求池，本 roadmap 统领编排）

| 配置域 | 子需求 | 接入的 AgentSoulConfig 字段 |
|---|---|---|
| 安全·权限 | [agent-permission-hitl](../01-需求池/agent-permission-hitl.md) | `sdk.permission_mode`、`human.*`（+ HITL 双向通道） |
| 工具 | [agent-tool-bridge](../01-需求池/agent-tool-bridge.md)（中层伞） | `tools`（含下列三子） |
| ├ 内置治理 | [agent-builtin-tool-governance](../01-需求池/agent-builtin-tool-governance.md) | `sdk.allowed_tools` 后端校验 + `sdk.disallowed_tools` |
| ├ MCP 桥接 | [agent-tool-bridge-mcp](../01-需求池/agent-tool-bridge-mcp.md) | `tools.dify_tools`（MCP 首批 + 框架地基） |
| └ native 桥接 | [agent-tool-bridge-native](../01-需求池/agent-tool-bridge-native.md) | `tools.dify_tools`（内置/API/插件） |
| 知识 | [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md) | `knowledge.sets` |
| 密钥 | [agent-secret-store](../01-需求池/agent-secret-store.md) | `env.secret_refs` |
| CLI 工具 | [agent-cli-tools-provisioning](../01-需求池/agent-cli-tools-provisioning.md) | `tools.cli_tools` |
| 模型参数 | **本 roadmap 新立** | `model.model_settings`（temperature/max_tokens 等）、`sdk.disallowed_tools` 收口 |

### 不包含（相邻线，引用不纳管）

- [agent-workspace-files](../01-需求池/agent-workspace-files.md) — 工作目录文件 CRUD/编辑器，母需求 edit-publish-frontend；管 workspace 而非 `.claude` 配置目录。`config_skills`/`config_files`/`files`/`config_note` 走"路线二（容器活文件）"，能力壳借它，但配置目录接入的归属待定。
- [agent-app-data-import-export](../01-需求池/agent-app-data-import-export.md) — 恢复应用时整包导入导出持久化 app-data。不是配置字段接入。
- [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md) — 发布线（P0），仅 C-4 provider 配置期校验沾边。
- [agent-runtime-network-quota-hardening](../01-需求池/agent-runtime-network-quota-hardening.md) — 对外开放前安全加固线。
- [agent-model-gateway](../01-需求池/agent-model-gateway.md) — Agent Node 内嵌模型代理与 Provider 凭据隔离；不属于 `env.secret_refs` 字段接入，以 internal listener + Provider adapter（当前 Anthropic adapter 直接依赖进程内 LiteLLM）取代模型 key 明文注入容器。

### 明确不做（决策已定，非缺口）

`sandbox`（决策 22，与固定容器规格冲突）、`app_variables`（决策 21）、`app_features`/`misc_legacy`（决策 20/23，仅前端或丢弃）、`sdk.max_budget_tokens`（决策 10 有意保持 None，靠 max_turns + 配额治理）。`memory` 结构化概念尚未进池（roadmap 远期）。

## 3. 现状链路（缺口所在）

```text
配置页 (AgentSoulConfig, 24 字段)
  → 持久化 snapshot
  → provision (create_agent_app_instance_task)
       → build_runtime_env      ← 只读 model + env.variables + 凭证        （config_injection.py:90-112）
       → build_launch_options_config ← 只读 system_prompt/allowed_tools/max_turns/effort （:115-124）
  → ensure(runtime_env) → 容器
       → agent_runner.load_launch_config
       → build_options → ClaudeAgentOptions  ← 5 项 + 硬编码 permission/cwd/tools （claude_agent_sdk_runtime.py:94-114）
```

缺口 = 上面两个 `build_*` 函数**没读**的所有字段：tools/knowledge/human/secret_refs/model_settings/permission_mode/disallowed_tools（详见 [总伞入口的现状盘点](../01-需求池/agent-config-runtime.md#接入现状与缺口2026-09-05-代码核实)）。

## 4. 阶段里程碑

> 依赖硬约束（调研确认）：permission-hitl 是架构级 P0，其反向通道被工具审批/cli 授权复用，排最前；tool-bridge-mcp 是桥接**框架地基**，native 与 rag 的形态都依赖它先定框架；cli-tools 授权边界依赖 permission-hitl。总伞已关单。仍单独跟进的子项：内置工具白名单治理、密钥库、cli_tools 自动安装。`model.model_settings` 未单独立项。

| 阶段 | 交付 | 依赖 | 状态 |
|---|---|---|---|
| **P0 安全底座** | permission_mode 菜单 + HITL 双向通道（问答/审批），让容器可在**非 bypass** 下运行 = [agent-permission-hitl](../01-需求池/agent-permission-hitl.md) | 无（架构级前置） | 已完成 |
| **P1a 工具治理** | 可见工具与自动批准已可配置；单一事实源和危险工具放行记录未做 = [agent-builtin-tool-governance](../01-需求池/agent-builtin-tool-governance.md) | 无 | 进行中 |
| **P1b 模型参数** | `model.model_settings` 能生效项接入（至少 max_tokens）= 本 roadmap 新立小需求；成本低、可最先 | 无 | 未立项 |
| **P2 工具桥接框架** | Dify 工具桥接框架 + MCP 首批 = [agent-tool-bridge-mcp](../01-需求池/agent-tool-bridge-mcp.md) | P0（工具放行依赖 HITL） | 已完成 |
| **P3a native 工具** | 内置/自定义 API/插件桥接 = [agent-tool-bridge-native](../01-需求池/agent-tool-bridge-native.md) | P2（复用框架） | 已完成 |
| **P3b 知识检索** | knowledge.sets 包装成检索工具/MCP = [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md) | P2（形态依赖 MCP 框架选型） | 已完成（一期） |
| **P3c 密钥库** | env.secret_refs 存储 + 运行时注入 = [agent-secret-store](../01-需求池/agent-secret-store.md) | 与 P2 同批（凭证注入通道） | 未完成，单独跟进 |
| **P4 CLI 工具** | cli_tools 声明式自动安装 = [agent-cli-tools-provisioning](../01-需求池/agent-cli-tools-provisioning.md) | P0（授权边界依赖 permission） | 未完成，单独跟进 |

> 分期原则：P0/P1 是"低成本 + 高感知 + 无外部依赖"先行；P2 是桥接地基，卡住 P3 全部；P4 独立可后置。每阶段以对应子需求的 PRD/TRD 收敛边界为准，本 roadmap 只定顺序与依赖。

## 5. 依赖关系

```text
permission-hitl (P0, 架构级)
   ├──→ tool-bridge-mcp (P2, 框架地基)
   │       ├──→ tool-bridge-native (P3a)
   │       └──→ rag-retrieval (P3b, 形态依赖 mcp 框架)
   ├──→ cli-tools-provisioning (P4, 授权边界依赖 permission)
   └──→ (工具放行/审批依赖 HITL 反向通道)

builtin-tool-governance (P1a) ── 独立，可与 P0 并行
model-settings (P1b, 新立)   ── 独立，成本最低
secret-store (P3c)           ── 管 Agent 业务密钥；不得默认沿用明文容器 env
agent-model-gateway (P0, Node 内嵌) ── 物理容器身份 + Snapshot 完整 credential_ref，Provider secret 仅在 Node 解密
```

## 6. 完成定义

- [ ] 8 条子需求（含 P1b 新立的 model-settings/disallowed_tools）均有 PRD/TRD 并收敛边界。
- [ ] ③ 类缺口中标"做"的字段全部有明确归属，无悬空；`AgentSoulConfig` 能力面与设计面对齐（除决策"不做"项）。
- [ ] SDK 侧不再有"配了不生效"的静默丢弃——非法/未支持配置有明确处理（校验拒绝或降级告警），不是无声吞掉。
- [ ] 每类新接入的配置都验证多租户边界（工具凭证/知识/密钥不串租户）。
- [ ] 容器可在**非 bypass** 权限模式下安全运行（P0 交付），解除第一刀遗留的"硬编码 bypassPermissions"安全洞。
- [ ] 各阶段 ADR/契约/测试结论一致；本 roadmap 全阶段交付后转"已完成"并归档。
