# AgentForge 开发路线图

> 状态: 已确认 | 日期: 2026-10-15

## 关联文档

- 目标形态: [platform-vision](../../目标形态/platform-vision.md)
- 当前主线 PRD: [claude-agent-sdk-client-migration](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 迁移规划: [claude-agent-sdk-client-migration-roadmap](./claude-agent-sdk-client-migration-roadmap.md)
- 需求池管理规范: [CLAUDE.md](../CLAUDE.md)

## 愿景

基于 Claude Agent SDK 构建多租户 Claude Agent 协作平台，将 Claude Code 的核心能力以 Web 服务形态交付给团队和企业用户。

## 当前位置

Dify legacy Agent / Workflow / Sandbox / Socket.IO 执行层已大规模剥离，仓库保留多租户 RBAC、知识库、插件、MCP、PostgreSQL、Redis、Celery、Docker 等基座。

Claude Agent SDK Client 迁移的 **Preview 功能主体已实现**；2026-08-30、commit `78731a90` 留有本机真实浏览器 + 容器 E2E 的历史通过记录（冷启动/多轮/Stop/刷新恢复/session resume/删除回收），但该证据不代表当前工作树，也不等于目标环境发布门禁通过。当前 Preview 消息模型为 **POST ACK + 独立 GET events 流**。旧全局 Worker / Redis 队列 / 自管 CLI subprocess 代码已于 2026-09-03、commit `8bca5a5f` 删除，原旧 chat 端点下线；主聊天接入 app-runtime 与目标环境 release gate 均未由该删除完成。配置注入第一刀、Preview 会话 UI、模型代理、权限/HITL、Workspace 文件、发布数据层、Service API、聊天附件，以及 schedule/webhook/plugin 触发均已按第一阶段验收关单。

---

## 如何使用本路线图

本文件是**需求池的进度管理台账**，不是一次性叙事文档。约定：

- **需求看板**中每一条对应 `01-需求池/` 的一个需求文件，状态字段必须与该文件首行状态**保持一致**（改需求文件状态时同步改这里）。
- 状态取值：`草稿`（需求入口，未进 PRD）｜`已确认`（方案已定待实现）｜`进行中`｜`已完成`｜`已废弃`。
- 优先级：`P0`（当前必做）｜`P1`｜`待做`（后续工程，形态待定）。
- 新增需求 → 先在 `01-需求池/` 建文件 → 在对应分区补一行；需求完成 → 状态改 `已完成` → 从看板移入「已完成基线」。
- 分区依据 AgentForge 目标形态（通用/知识/能力/编排/运行/分发）。

---

## 已完成基线（已交付需求，可追溯）

| 需求 | 分区 | 状态 | 交付要点 |
|---|---|---|---|
| [claude-agent-sdk-client-migration](../02-PRD/claude-agent-sdk-client-migration/prd.md) | 通用/运行 | 进行中 | Preview 功能主体已实现，历史本地 E2E 证据见验收文档；目标环境 release gate 未执行，旧链代码已删除但主聊天 app-runtime 接入未完成 |
| [agent-config-injection](../01-需求池/agent-config-injection.md) | 通用 | 已完成 | L1/L2 结构化注入 + 模型/凭证/endpoint 接线 + env.variables 已实现；历史测试不代表当前工作树，目标环境 release gate 未执行；permission/HITL 与 Publish 为独立需求 |
| [agent-session-history](../01-需求池/agent-session-history.md) | 运行 | 已完成 | preview/sessions 会话历史投影（SessionMessageView + 工具事件聚合）|
| [agent-preview-chatgpt-ui](../01-需求池/agent-preview-chatgpt-ui.md) | 通用 | 已完成 | preview 会话前端 Phase1 骨架 |
| [agent-preview-session-resume](../01-需求池/agent-preview-session-resume.md) | 运行 | 已完成 | SessionActor 区分创建/恢复，Runner 重启后 resume 续接 |
| [agent-preview-session-list-refresh](../01-需求池/agent-preview-session-list-refresh.md) | 运行 | 已完成 | 会话列表刷新 |
| [agent-chat-assistant-ui](../01-需求池/agent-chat-assistant-ui.md) | 通用 | 已完成 | 前端渲染层接入 assistant-ui（Phase 0/1/2）；Phase3 后端 HITL 已转 agent-permission-hitl |
| [agent-endpoint-change-session-invalidation](../01-需求池/agent-endpoint-change-session-invalidation.md) | 运行 | 已完成 | 换端点重建容器后旧 session 经 recreate 保留 transcript + resume 续接闭环；连不通反馈已拆 error-feedback |
| [agent-service-api](../01-需求池/agent-service-api.md) | 运行 | 已完成 | 复用 App API Key，接入 Published runtime；同一 Run 支持 blocking JSON 与 streaming SSE |
| [agent-chat-attachments](../01-需求池/agent-chat-attachments.md) | 通用 | 已完成 | Preview/Published 聊天直接上传附件；验收文档仍记真实长服务待执行 |
| [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md) | 运行 | 已完成（代码删除）| 2026-09-03 删除旧全局 Worker、Redis 队列、CLI subprocess 和三个旧 chat 端点；主聊天切 app-runtime 与 release gate 不在本需求内 |
| [trigger-agent-runtime-bridge](../01-需求池/trigger-agent-runtime-bridge.md) | 运行 | 已完成 | `SystemTriggeredSessionService` 以租户 owner、`dontAsk` 启动无人值守会话并写 `WorkflowTriggerLog`；真实链路门禁另行执行 |
| [schedule-trigger-agent](../01-需求池/schedule-trigger-agent.md) | 运行 | 已完成 | Beat poller 与 `run_schedule_trigger` 经底座唤起会话；console 计划 CRUD 与 trigger-card 已接入 |
| [webhook-trigger-agent](../01-需求池/webhook-trigger-agent.md) | 运行 | 已完成 | 入站 webhook 校验后返回 202，worker 经底座跑会话；console URL 与 trigger-card 已接入 |
| [plugin-trigger-agent](../01-需求池/plugin-trigger-agent.md) | 运行 | 已完成 | 插件事件源、订阅与 OAuth 经底座唤起 Agent Session |
| [agent-model-gateway](../01-需求池/agent-model-gateway.md) | 通用 | 已完成 | Node 内嵌模型代理第一阶段已验收；容器不持有 Provider secret |
| [agent-permission-hitl](../01-需求池/agent-permission-hitl.md) | 通用 | 已完成 | 权限模式与 HITL 双向通道第一阶段已验收 |
| [agent-preview-claude-native-ui](../01-需求池/agent-preview-claude-native-ui.md) | 通用 | 已完成 | Preview 对齐 Claude 原生样式的第一阶段已验收 |
| [agent-workspace-files](../01-需求池/agent-workspace-files.md) | 通用 | 已完成 | Workspace 文件与目录管理第一阶段已验收 |
| [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md) | 通用 | 已完成 | Preview 读草稿、Published 读冻结快照的发布数据层已验收 |
| [agent-tool-bridge](../01-需求池/agent-tool-bridge.md) | 能力 | 已完成 | Dify 工具接入伞需求关单；内置白名单治理仍单独跟进 |
| [agent-tool-bridge-mcp](../01-需求池/agent-tool-bridge-mcp.md) | 能力 | 已完成 | MCP 桥接框架与首批落地 |
| [agent-tool-bridge-native](../01-需求池/agent-tool-bridge-native.md) | 能力 | 已完成 | 内置、自定义 API、插件工具的进程内桥接 |
| [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md) | 知识 | 已完成 | 知识库检索一期已验收；索引执行体替换不在本期 |
| [agent-runtime-network-quota-hardening](../01-需求池/agent-runtime-network-quota-hardening.md) | 运行 | 已完成 | 以容器方案交付网络与资源边界 |
| [agent-config-runtime](../01-需求池/agent-config-runtime.md) | 通用 | 已完成 | 配置接入总伞关单；未完成子项为内置工具白名单、密钥库、cli_tools 自动安装 |
| [agent-edit-publish-frontend](../01-需求池/agent-edit-publish-frontend.md) | 通用 | 已完成 | 编辑/发布前端 7 项已关闭；斜杠命令拆为独立需求 |
| [agent-endpoint-change-error-feedback](../01-需求池/agent-endpoint-change-error-feedback.md) | 运行 | 已完成 | 换错端点或凭证后，发消息失败有明确错误并结束该轮 |

---

## 需求看板（活跃需求，按分区）

> 每条状态与 `01-需求池/` 对应文件同步。
>
> **配置接入类需求的跨分区编排**：下方「通用分区·permission-hitl」「能力分区·工具接入全家」「后续工程·secret/cli/rag」三处的"把 AgentSoulConfig 字段接入运行时"类需求，由独立子 roadmap [agent-config-runtime-roadmap](./agent-config-runtime-roadmap.md) 统一编排阶段与依赖（总伞入口 [agent-config-runtime](../01-需求池/agent-config-runtime.md)）。本看板保留各条目的活跃状态，阶段顺序以该子 roadmap 为准。

### 运行分区 · 迁移收尾（当前主线）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-session-management](../01-需求池/agent-session-management.md) | 已确认 | P1 | MVP 新增轻量 Session Catalog、精确 Group/active Session 菜单、未读与 Group/Archived 权威计数；顶部 New session → Ungrouped，支持按组新建/建组入组/加组/移出组；手动归档与 14 天无活动批处理 CAS 自动归档均清组，restore → Ungrouped；物理删除仅在 Archived 入口，删除 Catalog + 唯一 Transcript、不删 Workspace；`last_activity_at` 仅由 SDK metadata/成功 run 同步，业务 status 不从 SDK 推断；平台 ID = SDK ID，不建设消息副本或 reorder/group reorder |

### 通用分区 · 第二期可用性（配置注入第一刀拆出）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-slash-commands](../01-需求池/agent-slash-commands.md) | 草稿 | 中 | 从 edit/publish 前端拆出；对话输入支持 Claude 斜杠命令 |
| [contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md) | 草稿 | P1 | 契约生成体系修复（重新生成即删活接口，前端 session-transport 待迁 consoleClient）|
| [agent-detail-observability](../01-需求池/agent-detail-observability.md) | 草稿 | 中 | 详情页 logs/monitoring 面板 + ServiceApi/api-keys 卡（卡2）；三者均接老 Dify 数据源/引擎（Conversation/Message 表、`/chat-messages` service API），需基于 Claude runtime 重建数据源与 API-Key 入口（待 ADR 定 A1/A2）；同批仅卡1 WebApp 分享卡先做 |

### 能力分区 · 工具接入（伞需求 + 子需求）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-builtin-tool-governance](../01-需求池/agent-builtin-tool-governance.md) | 进行中 | P1 | 可见工具与自动批准已可配置；单一事实源和危险工具放行记录未做 |

### 运行分区 · 节点投放

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-node-placement](../01-需求池/agent-node-placement.md) | 已确认 | P1 | 创建 Agent 应用时指定已注册节点；预览与已发布同节点；按工作区、名额和 CPU/内存/可写层预留校验 |

### 运行分区 · 脱机入口登录态

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [service-api-login-binding](../01-需求池/service-api-login-binding.md) | 已确认 | P2 | trigger 登录态机制泛化为统一脱机登录态领域（统一表 + scope 判别）；Service API 以入口专属 scope(`service_api`）纳入，与 trigger 平行独立管理；app 共享级列为后备；存量 trigger 零行为变更 |

### 运行分区 · 后续工程（配置注入 ADR 明确"独立后续"）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-secret-store](../01-需求池/agent-secret-store.md) | 草稿 | 待做 | 密钥库 env.secret_refs（ADR 决策 16 定为独立后续）|
| [agent-cli-tools-provisioning](../01-需求池/agent-cli-tools-provisioning.md) | 草稿 | 待做 | cli_tools 自动安装管线（ADR 决策 13 定为独立后续）|
| [agent-app-data-import-export](../01-需求池/agent-app-data-import-export.md) | 草稿 | 待做 | 恢复应用时导入导出持久化 app-data（workspace、claude、attachments）；不含 runtime |

---

## 基础设施路线（roadmap 级，非单一需求池条目）

> **Session 列表管理已正式立项**为 [agent-session-management](../01-需求池/agent-session-management.md)：MVP 建设轻量 Catalog、稳定分页、标题搜索、精确菜单、未读和分组计数。Group 菜单仅 `Start new session in this group / New group / Rename group / Delete group`；active Session 菜单仅 `Resume / New group from session / Add to group / Remove from group / Mark as unread / Archive`。顶部 New session 固定进入 Ungrouped；Mark unread 即时更新，open/Resume 成功标 read。Session 支持手动归档与 14 天无活动的调度批处理 CAS 自动归档，归档清组，restore 固定进入 Ungrouped；物理删除仅保留在 Archived 入口，删除 Catalog 与唯一 Transcript、不删除 Workspace。`last_activity_at` 仅由 SDK metadata/成功 run 同步，业务 status 不从 SDK 推断。平台 ID 直接等于 SDK ID，Transcript 是消息唯一来源；不建设 binding、SessionStore/PG fallback、消息副本、mutation fence、active-run lease、拖拽 reorder 或 group reorder。

---

## 远期愿景（对应目标形态，尚未进入需求池）

按 AgentForge 目标形态分区，待迁移收尾与第二期可用性稳定后评估纳入：

| 分区 | 候选能力 |
|---|---|
| 知识 | Skills（可复用知识单元）、Rules（路径敏感指令）、Memory（跨会话记忆）|
| 能力 | LSP、Hooks |
| 编排 | Agent Teams（多代理协作）、Dynamic Workflows（JS 脚本并行）、Ultracode |
| 通用 | Commands（编排入口）、Agents 编辑器（专职子代理）；多 Agent 模型网关已从远期愿景转入 [agent-model-gateway](../01-需求池/agent-model-gateway.md) 正式需求 |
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
| Claude Agent SDK 索引 | `.claude/source/claude-agent-sdk/python-sdk-index.md` |
