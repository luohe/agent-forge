# AgentForge 开发路线图

> 状态: 已确认 | 日期: 2026-09-02

## 关联文档

- 目标形态: [platform-vision](../../目标形态/platform-vision.md)
- 当前主线 PRD: [claude-agent-sdk-client-migration](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 迁移规划: [claude-agent-sdk-client-migration-roadmap](./claude-agent-sdk-client-migration-roadmap.md)
- Session 持久化路线: [agent-session-persistence-roadmap](./agent-session-persistence-roadmap.md)
- 应用级沙箱路线: [agent-runtime-sandbox-roadmap](./agent-runtime-sandbox-roadmap.md)
- 旧方案归档族（agent-sdk-mvp，已废弃）: [agent-sdk-mvp-legacy](../99-归档/agent-sdk-mvp-legacy/README.md)

## 愿景

基于 Claude Agent SDK 构建多租户 Claude Agent 协作平台，将 Claude Code 的核心能力以 Web 服务形态交付给团队和企业用户。

## 当前位置

Dify legacy Agent / Workflow / Sandbox / Socket.IO 执行层已大规模剥离，仓库保留多租户 RBAC、知识库、插件、MCP、PostgreSQL、Redis、Celery、Docker 等基座。

**Claude Agent SDK Client 迁移（App 容器运行时）核心链路已经真实浏览器 E2E 验证通过**（冷启动/多轮/Stop/刷新恢复/会话 resume/删除回收）；配置注入第一刀、preview 会话 UI（含 assistant-ui 渲染层）、会话历史投影均已交付。当前处于**第二期可用性**推进阶段：主链路旧运行时退役、权限/HITL、发布数据层、工具接入等需求陆续展开。

---

## 如何使用本路线图

本文件是**需求池的进度管理台账**，不是一次性叙事文档。约定：

- **需求看板**中每一条对应 `01-需求池/` 的一个需求文件，状态字段必须与该文件首行状态**保持一致**（改需求文件状态时同步改这里）。
- 状态取值：`草稿`（需求入口，未进 PRD）｜`已确认`（方案已定待实现）｜`进行中`｜`已完成`｜`已废弃`。
- 优先级：`P0`（当前必做）｜`P1`｜`待做`（后续工程，形态待定）。
- 新增需求 → 先在 `01-需求池/` 建文件 → 在对应分区补一行；需求完成 → 状态改 `已完成` → 从看板移入「已完成基线」。
- 分区依据 AgentForge 目标形态（通用/知识/能力/编排/运行/分发）。

---

## 历史阶段（已完成，仅存档）

删除后基线整备到 Agent SDK 首个方案设计，分四阶段完成，产物已归档，仅作追溯：

| 阶段 | 结果 | 产物 |
|---|---|---|
| A 稳定化基线 | ✅ 删除后仓库可启动、边界清晰 | [post-deletion-debt-cleanup-plan](../99-归档/post-deletion-debt-cleanup-plan.md) |
| B Stub 债务审计 | ✅ 残留 stub 分层归类、加固 fail-fast | [stub-debt-audit](../99-归档/stub-debt-audit.md) |
| C+D Agent SDK MVP 设计与实现 | ⚠️ **方案已废弃** | agent-sdk-mvp（Claude session 走数据库 + 全局 Worker + CLI subprocess）方案被 app-runtime 容器化方案取代，整族归档见 [agent-sdk-mvp-legacy](../99-归档/agent-sdk-mvp-legacy/README.md) |

> **删除后债务总台账**：[post-deletion-debt](../01-需求池/post-deletion-debt.md)（已确认）记录 legacy 执行层删除后需重新对接的功能点；其中各 P0 项已拆为独立需求分别跟进（见看板：webhook/schedule 触发、trigger 桥接等），本台账作为债务索引保留。

> agent-sdk-mvp 方案虽废弃，但其旧运行时代码仍存在于仓库、仍是主聊天链路，退役由需求 [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md) 承接（见下方看板）。

---

## 已完成基线（已交付需求，可追溯）

| 需求 | 分区 | 状态 | 交付要点 |
|---|---|---|---|
| [claude-agent-sdk-client-migration](../02-PRD/claude-agent-sdk-client-migration/prd.md) | 通用/运行 | 进行中 | app-runtime 容器化运行时核心链路已 E2E 验证；剩余 release-gate + remove-legacy（见看板）|
| [agent-config-injection](../01-需求池/agent-config-injection.md) | 通用 | 已完成 | 第一刀：L1/L2 结构化注入 + 模型/凭证/endpoint 接线 + env.variables（permission/HITL/publish 已拆出）|
| [agent-session-history](../01-需求池/agent-session-history.md) | 运行 | 已完成 | preview/sessions 会话历史投影（SessionMessageView + 工具事件聚合）|
| [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md) | 通用 | 已完成 | preview 会话前端 Phase1 骨架 |
| [agent-preview-session-resume](../01-需求池/agent-preview-session-resume.md) | 运行 | 已完成 | SessionActor 区分创建/恢复，Runner 重启后 resume 续接 |
| [agent-preview-session-list-refresh](../01-需求池/agent-preview-session-list-refresh.md) | 运行 | 已完成 | 会话列表刷新 |
| [agent-chat-assistant-ui](../01-需求池/agent-chat-assistant-ui.md) | 通用 | 已完成 | 前端渲染层接入 assistant-ui（Phase 0/1/2）；Phase3 后端 HITL 已转 agent-permission-hitl |

---

## 需求看板（活跃需求，按分区）

> 每条状态与 `01-需求池/` 对应文件同步。

### 运行分区 · 迁移收尾（当前主线）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md) | 草稿 | P1 | 迁移主体已完成，待目标环境真实 E2E 发布门禁（storage-opt 配额 / 节点不可用场景）|
| [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md) | 草稿 | P1 | **依赖 release-gate 通过**；删 agent-sdk-mvp 旧链（全局 Worker + Redis 队列 + CLI subprocess），主聊天链路切到 app-runtime |
| [agent-endpoint-change-session-invalidation](../01-需求池/agent-endpoint-change-session-invalidation.md) | 草稿 | P1 | 配置变更→容器重建后的会话失效处理（提示/开新会话）|

### 通用分区 · 第二期可用性（配置注入第一刀拆出）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-permission-hitl](../01-需求池/agent-permission-hitl.md) | 草稿 | **P0** | 权限模式 + HITL `can_use_tool` 双向通道（架构级，含 assistant-ui Phase3 前端审批 UI）；当前运行时仍硬编码 bypassPermissions |
| [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md) | 草稿 | **P0** | 发布数据层 E-3 + provider 配置期校验（PRD 第一刀必做，实现被剔除需补齐）|
| [agent-edit-publish-frontend](../01-需求池/agent-edit-publish-frontend.md) | 草稿 | 中 | edit/publish 前端界面（母需求，assistant-ui 是其实现选型）|
| [agent-workspace-files](../01-需求池/agent-workspace-files.md) | 草稿 | 中 | 文件管理 CRUD；地基（local_file_store/路径校验）已落地，中间层 read/write + 前端面板待建 |
| [contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md) | 草稿 | P1 | 契约生成体系修复（重新生成即删活接口，前端 session-transport 待迁 consoleClient）|

### 能力分区 · 工具接入（伞需求 + 子需求）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-tool-bridge](../01-需求池/agent-tool-bridge.md) | 草稿 | P1 | 伞需求：SDK 内置工具治理 + Dify 四类工具桥接 |
| [agent-tool-bridge-mcp](../01-需求池/agent-tool-bridge-mcp.md) | 草稿 | P1 | 桥接框架 + MCP 首批（SDK 原生 mcp_servers，成本最低，先行验证框架）|
| [agent-tool-bridge-native](../01-需求池/agent-tool-bridge-native.md) | 草稿 | P1 | **依赖 mcp 子需求先定框架**；内置/自定义API/插件工具进程内适配 |
| [agent-builtin-tool-governance](../01-需求池/agent-builtin-tool-governance.md) | 草稿 | P1 | 内置工具白名单治理（前端已部分落地，补后端；低风险可独立先行）|

### 运行分区 · 触发器接入（依赖 Session 持久化）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [trigger-agent-runtime-bridge](../01-需求池/trigger-agent-runtime-bridge.md) | 草稿 | P1（第二期后）| 事件触发 Agent Session 统一底座；**依赖 Session 持久化** |
| [schedule-trigger-agent](../01-需求池/schedule-trigger-agent.md) | 草稿 | P1（第二期后）| **依赖 trigger 桥接**；重注册 Beat poller + run_schedule_trigger 唤起会话 |
| [webhook-trigger-agent](../01-需求池/webhook-trigger-agent.md) | 草稿 | P1（第二期后）| **依赖 trigger 桥接**；入站 webhook 唤起会话 + 鉴权/配额 |

### 运行分区 · 后续工程（配置注入 ADR 明确"独立后续"）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-secret-store](../01-需求池/agent-secret-store.md) | 草稿 | 待做 | 密钥库 env.secret_refs（ADR 决策 16 定为独立后续）|
| [agent-cli-tools-provisioning](../01-需求池/agent-cli-tools-provisioning.md) | 草稿 | 待做 | cli_tools 自动安装管线（ADR 决策 13 定为独立后续）|
| [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md) | 草稿 | 待做 | 知识库包装成检索工具/MCP（ADR 决策 18 要做，形态待定）|

---

## 基础设施路线（roadmap 级，非单一需求池条目）

| 路线 | 分区 | 说明 |
|---|---|---|
| [Agent Session 持久化](./agent-session-persistence-roadmap.md) | 运行 | 完整 Session 管理：列表/标题/删除/TTL/分享；触发器接入的前置 |
| [Agent Runtime 应用级沙箱](./agent-runtime-sandbox-roadmap.md) | 运行 | 从最小加固演进到每任务容器、网络出口隔离、租户资源治理。注：该路线要求在 `01-需求池/` 建 `agent-runtime-sandbox` 入口，**当前尚未建，待补** |

---

## 远期愿景（对应目标形态，尚未进入需求池）

按 AgentForge 目标形态分区，待迁移收尾与第二期可用性稳定后评估纳入：

| 分区 | 候选能力 |
|---|---|
| 知识 | Skills（可复用知识单元）、Rules（路径敏感指令）、Memory（跨会话记忆）|
| 能力 | LSP、Hooks |
| 编排 | Agent Teams（多代理协作）、Dynamic Workflows（JS 脚本并行）、Ultracode |
| 通用 | Commands（编排入口）、Agents 编辑器（专职子代理）、Claude 兼容模型代理（Anthropic-compatible proxy）|
| 分发 | Plugins、Marketplace |

---

## 核心原则

1. **不再按名称大规模删除** — 后续删除必须基于引用图和影响面扫描。
2. **已删执行路径不能静默成功** — stub 要么 raise，要么彻底移除。
3. **文档和代码同步** — 每批变更后更新台账，不让规划和现实漂移。
4. **先稳后建** — 在基线清晰前不铺开 AgentForge 全量功能。
5. **最小切片验证** — 每个需求只做一个垂直闭环，验证后再扩展。

---

## 相关文档

| 文档 | 路径 |
|---|---|
| 目标形态 | `docs/action/目标形态/platform-vision.md` |
| 需求池管理规范 | `docs/action/需求开发/CLAUDE.md` |
| 旧方案归档族 | `docs/action/需求开发/99-归档/agent-sdk-mvp-legacy/README.md` |
| 删除后债务清理 | `docs/action/需求开发/99-归档/post-deletion-debt-cleanup-plan.md` |
| Stub 债务审计 | `docs/action/需求开发/99-归档/stub-debt-audit.md` |
| Claude Agent SDK 索引 | `.claude/source/claude-agent-sdk/python-sdk-index.md` |

> 注：历史迁移目录 `docs/action/reform/`、`docs/action/修改进度总结/` 当前不在仓库中，历史归档以 `docs/action/需求开发/99-归档/` 为准。
