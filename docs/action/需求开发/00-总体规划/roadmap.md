# AgentForge 开发路线图

> 状态: 已确认 | 日期: 2026-09-07

## 关联文档

- 目标形态: [platform-vision](../../目标形态/platform-vision.md)
- 当前主线 PRD: [claude-agent-sdk-client-migration](../02-PRD/claude-agent-sdk-client-migration/prd.md)
- 迁移规划: [claude-agent-sdk-client-migration-roadmap](./claude-agent-sdk-client-migration-roadmap.md)
- 需求池管理规范: [CLAUDE.md](../CLAUDE.md)

## 愿景

基于 Claude Agent SDK 构建多租户 Claude Agent 协作平台，将 Claude Code 的核心能力以 Web 服务形态交付给团队和企业用户。

## 当前位置

Dify legacy Agent / Workflow / Sandbox / Socket.IO 执行层已大规模剥离，仓库保留多租户 RBAC、知识库、插件、MCP、PostgreSQL、Redis、Celery、Docker 等基座。

Claude Agent SDK Client 迁移的 **Preview 功能主体已实现**；2026-08-30、commit `78731a90` 留有本机真实浏览器 + 容器 E2E 的历史通过记录（冷启动/多轮/Stop/刷新恢复/session resume/删除回收），但该证据不代表当前工作树，也不等于目标环境发布门禁通过。当前 Preview 消息模型为 **POST ACK + 独立 GET events 流**。旧全局 Worker / Redis 队列 / 自管 CLI subprocess 代码已于 2026-09-03、commit `8bca5a5f` 删除，原旧 chat 端点下线；主聊天接入 app-runtime 与目标环境 release gate 均未由该删除完成。配置注入第一刀、Preview 会话 UI（含 assistant-ui 渲染层）、会话历史投影已实现；权限/HITL 与 Publish 数据层仍是相互独立的草稿需求。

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

---

## 需求看板（活跃需求，按分区）

> 每条状态与 `01-需求池/` 对应文件同步。
>
> **配置接入类需求的跨分区编排**：下方「通用分区·permission-hitl」「能力分区·工具接入全家」「后续工程·secret/cli/rag」三处的"把 AgentSoulConfig 字段接入运行时"类需求，由独立子 roadmap [agent-config-runtime-roadmap](./agent-config-runtime-roadmap.md) 统一编排阶段与依赖（总伞入口 [agent-config-runtime](../01-需求池/agent-config-runtime.md)）。本看板保留各条目的活跃状态，阶段顺序以该子 roadmap 为准。

### 运行分区 · 迁移收尾（当前主线）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md) | 草稿 | P1 | Preview 功能主体已实现；目标环境真实 E2E、容器规格、storage-opt 配额、节点不可用场景均待执行，未通过前不得宣称发布完成 |
| [agent-service-api](../01-需求池/agent-service-api.md) | 已确认 | **P0** | 复用 Dify App API Key 外壳，接入 Published Claude Agent Runtime；同一 Run 同时支持 blocking JSON 与 streaming SSE，blocking 使用 `dontAsk` |
| [agent-model-gateway](../01-需求池/agent-model-gateway.md) | 进行中 | **P0** | Agent Node 同进程独立 internal listener；LiteLLM 是 Node 内嵌直接依赖而非服务；容器零 Provider secret，保存时后端固化完整 `credential_ref`，运行按物理容器身份授权；Provider 通过 adapter 扩展，当前实现 Anthropic |
| [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md) | 已完成（代码删除）| P1 | 2026-09-03、commit `8bca5a5f` 删除旧全局 Worker + Redis 队列 + CLI subprocess + 三个旧 chat 端点；**主聊天切 app-runtime 与 release gate 均未完成**，见 [执行记录](../99-归档/remove-legacy-agent-runtime-execution.md) |
| [agent-endpoint-change-error-feedback](../01-需求池/agent-endpoint-change-error-feedback.md) | 草稿 | P1 | 换错端点/凭证后运行期发消息连不通的错误反馈（区分配置类失败，避免"无响应"）；session 失效链路已闭环拆出 |
| [agent-session-management](../01-需求池/agent-session-management.md) | 已确认 | P1 | MVP 新增轻量 Session Catalog、精确 Group/active Session 菜单、未读与 Group/Archived 权威计数；顶部 New session → Ungrouped，支持按组新建/建组入组/加组/移出组；手动归档与 14 天无活动批处理 CAS 自动归档均清组，restore → Ungrouped；物理删除仅在 Archived 入口，删除 Catalog + 唯一 Transcript、不删 Workspace；`last_activity_at` 仅由 SDK metadata/成功 run 同步，业务 status 不从 SDK 推断；平台 ID = SDK ID，不建设消息副本或 reorder/group reorder |

### 通用分区 · 第二期可用性（配置注入第一刀拆出）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-permission-hitl](../01-需求池/agent-permission-hitl.md) | 草稿 | **P0** | 权限模式 + HITL `can_use_tool` 双向通道（架构级，含 assistant-ui Phase3 前端审批 UI）；当前运行时仍硬编码 bypassPermissions |
| [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md) | 草稿 | **P0** | 发布数据层 E-3 + provider 配置期校验（PRD 第一刀必做，实现被剔除需补齐）|
| [agent-edit-publish-frontend](../01-需求池/agent-edit-publish-frontend.md) | 草稿 | 中 | edit/publish 前端界面（母需求，assistant-ui 是其实现选型）|
| [agent-preview-claude-native-ui](../01-需求池/agent-preview-claude-native-ui.md) | 进行中 | **P0** | 通用 Preview UI 与 TaskCreate/TaskUpdate/TaskGet/TaskList 聚合卡片均已完成代码、自动化测试和真实 Preview 验收；整体需求仍按 PRD 的其他完成条件保持进行中 |
| [agent-workspace-files](../01-需求池/agent-workspace-files.md) | 进行中 | 中 | Node Agent 宿主机文件/目录 CRUD、递归删除、重命名和移动；安全 POSIX active store，后续 OpenDAL S3 快照/物化 |
| [agent-chat-attachments](../01-需求池/agent-chat-attachments.md) | 已确认 | 中 | Preview/Published 聊天直接上传附件；逐文件临时上传，上传完成后发送，Claude transcript 为事实源，历史严格复用 SDK 当前链 |
| [contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md) | 草稿 | P1 | 契约生成体系修复（重新生成即删活接口，前端 session-transport 待迁 consoleClient）|
| [agent-detail-observability](../01-需求池/agent-detail-observability.md) | 草稿 | 中 | 详情页 logs/monitoring 面板 + ServiceApi/api-keys 卡（卡2）；三者均接老 Dify 数据源/引擎（Conversation/Message 表、`/chat-messages` service API），需基于 Claude runtime 重建数据源与 API-Key 入口（待 ADR 定 A1/A2）；同批仅卡1 WebApp 分享卡先做 |
| [agent-webapp-site-branding](../01-需求池/agent-webapp-site-branding.md) | 草稿 | 中 | agent 运行页（Claude 原生 UI）只渲染 site 的 title+图标，品牌设置里的描述/主题色/输入框提示/版权等填了不展示（数据已通，UI 未接）；实现后恢复详情页"品牌设置"按钮 |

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
| [plugin-trigger-agent](../01-需求池/plugin-trigger-agent.md) | 进行中 | P1（第二期后）| **依赖 trigger 桥接**；复用原 Dify 插件触发生态（第三方事件源+订阅+OAuth）→ Agent Session；文档阶段（PRD/ADR/TRD/契约/拆解）已完成，进入编码 |

### 运行分区 · 后续工程（配置注入 ADR 明确"独立后续"）

| 需求 | 状态 | 优先级 | 依赖 / 说明 |
|---|---|---|---|
| [agent-secret-store](../01-需求池/agent-secret-store.md) | 草稿 | 待做 | 密钥库 env.secret_refs（ADR 决策 16 定为独立后续）|
| [agent-cli-tools-provisioning](../01-需求池/agent-cli-tools-provisioning.md) | 草稿 | 待做 | cli_tools 自动安装管线（ADR 决策 13 定为独立后续）|
| [agent-rag-retrieval-tool](../01-需求池/agent-rag-retrieval-tool.md) | 草稿 | 待做 | 知识库包装成检索工具/MCP（ADR 决策 18 要做，形态待定）|
| [agent-runtime-network-quota-hardening](../01-需求池/agent-runtime-network-quota-hardening.md) | 草稿 | 中 | 运行时安全加固：容器网络出口隔离 + workspace 配额（**对外开放前必做**；文件/进程隔离已由 app-runtime 实现）|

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
