# Agent 配置注入（AgentSoulConfig → 容器化 Claude 运行时）

> 状态: 已完成（第一刀） | 日期: 2026-08-30 | 更新: 2026-09-02
>
> 第一刀（L1/L2 结构化注入）已交付，commit `c423f095`。其中“模型凭据经容器 env 注入”只是当时的过渡实现，现已由 [Agent Node 内嵌模型代理](./agent-model-gateway.md) 取代，不能继续作为目标态或安全完成项。非第一刀项已拆为独立需求：permission/HITL/限流 → [agent-permission-hitl](./agent-permission-hitl.md)；发布数据层/provider 校验 → [agent-publish-data-layer](./agent-publish-data-layer.md)；L3 文件能力 → [agent-workspace-files](./agent-workspace-files.md)。

## 关联文档

- 总体规划: [roadmap](../00-总体规划/roadmap.md)（第二期）
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- PRD（第一刀边界）: [agent-config-injection](../02-PRD/agent-config-injection.md)
- 后端 TRD（第一刀技术方案）: [agent-config-injection-backend](../03-TRD/agent-config-injection-backend.md)
- 前端 TRD（第一刀技术方案）: [agent-config-injection-frontend](../03-TRD/agent-config-injection-frontend.md)
- 相关需求: [agent-preview-session-resume](./agent-preview-session-resume.md)、[post-deletion-debt](./post-deletion-debt.md)、[agent-workspace-files](./agent-workspace-files.md)（L3 文件能力承接）
- 拆出需求（2026-09-01）: [agent-permission-hitl](./agent-permission-hitl.md)（permission 菜单 I-2 + HITL M-3 + 限流 M-2）、[agent-publish-data-layer](./agent-publish-data-layer.md)（发布数据层 E-3 + provider 校验 C-4）
- 后续工程承接（2026-09-01）: [agent-tool-bridge](./agent-tool-bridge.md)（承接本文档范围中列为「独立后续工程」的 Dify 工具桥接，并补齐 SDK 内置工具的白名单治理）
- 衍生技术债（2026-09-01）: [contracts-regeneration-fix](./contracts-regeneration-fix.md)（F-1 前端因契约无法重新生成而临时用本地手写类型，需修复生成体系后清理）
- E2E 验证发现的 bug 拆分（2026-09-01）: [agent-preview-session-list-refresh](./agent-preview-session-list-refresh.md)（已修，session 列表刷新）、[agent-endpoint-change-session-invalidation](./agent-endpoint-change-session-invalidation.md)（换端点后旧 session 失效处理，核对后确认已闭环）、[agent-endpoint-change-error-feedback](./agent-endpoint-change-error-feedback.md)（2026-09-03 拆出：换错端点/凭证运行期连不通的错误反馈）

---

## 一句话

让容器化的 Claude Agent 运行时**真正作为「这个 agent」运行**——第一刀已把 `AgentSoulConfig` 的人设、模型选择、工具选择、运行参数与普通明文 env 接入容器。模型 Provider 凭据不再属于配置注入容器的目标态，改由 Node 根据 snapshot 的 `credential_ref` 在容器外解析。独立 HITL/permission、Publish 与 L3 文件能力不属于该完成口径。

## 优先级

**P0（第二期地基）**——这是删除旧全局 Worker 链的硬前置。

## 背景（实证）

第一期容器化 preview 链只把一个 `model` 字符串注入容器，agent 的 system prompt / 工具 / 权限 / 技能**一样都没进去**。今天的容器是一个"裸 Claude Code 运行时"，不是"这个 agent 的运行"。真正读 `AgentConfigSnapshot`、注入配置的代码，只长在**要删的旧全局 Worker 链**（`worker.py` + `adapter.py`）上。

**含义**：删旧链 = 新容器链必须重新长出"把 agent 配置注入容器"的能力，否则 preview/publish 永远是裸运行时。这不是可选优化，是删旧链的前置条件。

## 两个已确认的关键安全洞（实证）

1. **运行时违反配置模型的安全约定**：`build_options` 硬编码 `permission_mode="bypassPermissions"`（`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py:93`），而 `AgentSoulSdkConfig` 特意把 `permission_mode` 限死为 `default/plan/acceptEdits`（注释明写"防生产环境意外绕过权限系统"）。
2. **node 级共享 key**：Anthropic key 以容器 env 注入，且当前是**整个 node 一把共享 key**（`entrypoints/agent_node.py:135` 启动读一次，节点上所有 App 容器共用）——多租户下 A 租户容器用着为 B 配的 key。

## 范围

对 `AgentSoulConfig` 全部 24 项配置逐项确认了取舍。完整决策见 ADR。第一刀边界：

- **第一刀已做**：L1/L2 结构化注入（人设、模型选择、当前工具选择、max_turns、effort）+ env.variables + 对应前端工具选择/采样参数收敛。当时落地的租户凭据 env 通道已由 Node 内嵌模型代理替代，不再计作安全目标态。这里的“工具选择”是当时配置字段的接线；当前 runtime 仍把最终集合同时写入 `tools` 与 `allowed_tools` 并固定 bypass，其语义拆分与 permission/HITL 归独立需求。
- **第一刀明确排除**：permission/HITL（含 AskUserQuestion / ExitPlanMode 解禁）、Publish 数据层/role-aware resolver、L3 路线二文件能力。System/rate-limit notice 后端已有部分实现，但全链路闭环仍由独立需求核验。
- **独立后续工程**：Dify 工具桥接（→ [agent-tool-bridge](./agent-tool-bridge.md)）、RAG 检索工具（→ [agent-rag-retrieval-tool](./agent-rag-retrieval-tool.md)）、cli_tools 自动安装（→ [agent-cli-tools-provisioning](./agent-cli-tools-provisioning.md)）、agent 密钥库（→ [agent-secret-store](./agent-secret-store.md)）。
- **对外开放前必做**：目录快照、跨用户隔离、网络出口隔离、HITL 审批 UI、平台托管+额度扣减。
- **明确不做**：sandbox 自定义容器（与固定规格冲突）、语音/内容审核、app_variables、人工介入、misc_legacy。

## 退出条件

- 容器化 preview 运行时已按第一刀范围接收人设、模型选择、工具选择、运行参数与普通明文 env，不再是裸运行时。
- 第一刀结构化配置注入已在新容器链复现；这不等价于 HITL、Publish、L3 文件能力已完成。
- Provider 凭据必须由 [Agent Node 内嵌模型代理](./agent-model-gateway.md) 在容器外按 tenant 与显式 `credential_ref` 解析，容器保持零 Provider secret；permission 仍固定 `bypassPermissions`，并与 `tools == allowed_tools` 的语义拆分一起由 [agent-permission-hitl](./agent-permission-hitl.md) 承接。
