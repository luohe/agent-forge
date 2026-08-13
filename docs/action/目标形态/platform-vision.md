# AgentForge — 多租户 Claude Agent 协作平台

## 愿景

AgentForge 在现有 Dify 平台基座上增量演进，将 Claude Agent SDK 的核心能力（自主规划执行、工具调用、MCP 连接、多代理编排）以 Web 服务形态交付给团队和企业用户。平台复用 Dify 已有的多租户体系、插件生态、MCP 双向连接、知识库系统和存储适配层，聚焦于将 Claude Agent 的自主规划执行能力与 Skills/Rules/Hooks/MCP/Memory 知识治理体系整合为统一的在线产品。通过内置 Marketplace 生态，实现 Agent 能力的标准化打包、分发与复用。

## 六大模块分区

| 分区 | 定位 | 包含模块 |
|------|------|----------|
| **通用** | 核心运行时与编排基座 | Agent SDK、Commands、Agents、Settings、功能特性 |
| **知识** | Agent 三层知识注入架构 | Skills、Rules、Memory |
| **能力** | 感知-连接-控制能力层 | LSP、MCP、Hooks |
| **编排** | 多代理协作指挥中枢 | Agent Teams、动态工作流、Ultracode |
| **运行** | 会话启动与自动调度 | 会话配置、定时任务调度 |
| **分发** | 生态流通基础设施 | Plugins 插件分发系统 |

## 核心模块概览

### 通用 — 核心运行时与编排基座

定义了用户意图从接收、分派、执行到管控的完整生命周期。Agent SDK 提供底层运行时能力，Commands 作为顶层编排入口，Agents 作为受围栏约束的执行单元，Settings 提供横切治理面，Features 补充运行时增强特性。

### 知识 — Agent 三层知识注入架构

管理和注入 Claude 执行任务所需的领域知识、编码规范和历史经验。三层分级注入：CLAUDE.md 始终加载 + Rules 按路径匹配懒加载 + Skills 按需显式调用。

### 能力 — 感知-连接-控制能力层

Agent 与外部世界交互的核心扩展机制。LSP 提供语义代码理解，MCP 提供标准化外部工具连接，Hooks 提供生命周期事件的自动化拦截与响应。

### 编排 — 多代理协作指挥中枢

从人工编排到半自动编排再到全自动编排的完整谱系。Agent Teams 多智能体协作、动态工作流脚本编排、Ultracode 全力以赴模式。

### 运行 — 会话启动与自动调度

精确控制每次 Agent 会话的行为边界，以及让 Agent 按时间维度自动重复执行任务。

### 分发 — 生态流通基础设施

Agent 能力从创建者流转到使用者的标准化打包、版本管理与市场化流通机制。

## Marketplace 愿景

定位为「Claude Agent 能力的 App Store」，核心可交易制品类型：

1. **Skills 技能包** — 自包含知识单元，市场主力商品
2. **Agent 定义模板** — 领域专家型/受限执行者型/批量研究型
3. **MCP 连接器** — JSON 声明式服务器配置包
4. **Hook 规则包** — 安全策略/审计合规/CI-CD 集成模板
5. **工作流脚本** — 代码审查/文件迁移/穷举审计等编排经验
6. **综合插件 Plugin** — 多种组件打包为单一安装单元

**治理机制：**
- 依赖图管理 — 安装时自动解析依赖，提示缺失组件
- 版本兼容性 — 语义化版本锁定，标注最低平台版本
- 安全审核 — 外部 CLI 依赖标注、敏感端点审核、Hook 脚本沙箱校验
- 多源分发 — 官方源 + 社区源 + 企业私有源（复用 Plugin Daemon Registry 协议）

**商业模式：**
- 免费+付费混合，按 Token 开销和组件复杂度定价
- always-on（持续成本）vs on-invoke（按调用计费）两层成本模型
- 支持 fork/定制，鼓励社区生态演化

## 技术栈

| 层 | 选型 | 理由 |
|----|------|------|
| 后端语言 | Python 3.12 | 现有 Dify 后端语言，Claude Agent SDK 有完整 Python 版本 |
| 后端框架 | Flask 3.1 + Flask-RESTX | 现有 8 个 Blueprint（console/service_api/web/openapi/files/inner_api/mcp/trigger），Resource 类路由模式成熟 |
| 参数校验 | Pydantic v2 BaseModel | DifyConfig 已基于 Pydantic BaseSettings；新 API 参数用 Pydantic 模型 |
| ORM | SQLAlchemy 2.0 + Flask-SQLAlchemy | TypeBase (MappedAsDataclass) 新模型基类，UUIDv7 主键 |
| 数据库 | PostgreSQL 15+ | 会话持久化 + 租户数据 + Marketplace 元数据，JSONB 存储灵活配置 |
| 缓存 | Redis 7+ | Session 状态 + pub-sub 实时通知 + 分布式锁 |
| Agent 引擎 | Claude Agent SDK Python | `query()` 单次任务 / `ClaudeSDKClient` 连续会话；每个租户独立 cwd/env |
| 流式推送 | SSE (主) + Socket.IO (协作) | SSE 用于 Agent 消息流推送（现有模式）；Socket.IO 用于多人协作编辑 (loro-crdt) |
| 异步任务 | Celery 5.6 + Beat | 51 个 task 文件 + worker_beat 容器已部署；新增 Agent 定时执行扩展 task 类型 |
| 进程模型 | Gunicorn + gevent worker | 高并发连接处理，SSE 长连接友好 |
| 插件系统 | Plugin Daemon (Go, 端口 5002) | 独立进程，Python 通过 HTTP 通信；支持 tool/model/endpoint/agent/trigger 多种插件类型 |
| 前端框架 | Next.js 16.2 (App Router) + React 19 | 现有前端架构，standalone 输出模式 |
| 前端样式 | Tailwind CSS 4.3 + @langgenius/dify-ui | 自有设计系统组件库 |
| 状态管理 | Jotai (原子) + Zustand (复杂 store) + TanStack Query (服务端状态) | 三层分工明确 |
| API 客户端 | @orpc/client + @orpc/tanstack-query (新标准) | 生成式契约客户端 + 缓存集成；旧 ky 层逐步迁移 |
| 认证 | Flask-Login + JWT (HS256) | 按 Blueprint 区分认证方式 |
| 权限 | RBAC 五种角色 | owner/admin/editor/normal/dataset_operator |
| 租户模型 | Account + Tenant + TenantAccountJoin | 成熟多租户体系，新模块直接关联 tenant_id |
| MCP | 已有 client (SSE/Streamable) + server (Streamable HTTP) | `core/mcp/` 完整实现，与 SDK `mcp_servers` 配置桥接 |
| 存储 | 13+ 种适配器 | S3/OSS/GCS/Azure Blob/Tencent COS 等 |
| 部署 | Docker Compose | api + worker + worker_beat + web + plugin_daemon + nginx + ssrf_proxy |

## Sprint 路线图

| Sprint | 目标 | 核心内容 |
|--------|------|----------|
| **S0** | Agent SDK 集成基座 | 引入 `claude-code-sdk` 依赖、创建 `core/agent_sdk/` 适配层、AgentSession/AgentMessage/AgentRun 数据模型、SSE streaming 通道、基本对话闭环 |
| **S1** | 多租户隔离与安全 | 按租户隔离 cwd/env、PermissionMode 配置、HITL 权限确认交互、审计日志、与现有 RBAC 集成 |
| **S2** | 知识治理中心 | Skills CRUD + 在线编辑、Rules 管理 + glob 路径匹配、Memory 多层管理、上下文注入到 SDK `query()` 调用 |
| **S3** | Commands + Agents 编排 | 斜杠命令定义与执行、子代理配置与调度、Command→Agent→Skill 三层编排链路、前端斜杠自动补全 |
| **S4** | 能力层增强 | Hooks 生命周期事件 + Python callback、现有 MCP 复用并桥接 SDK `mcp_servers`、LSP 集成按租户隔离 |
| **S5** | 多代理编排 | Agent Teams 多智能体协作、Python 动态工作流脚本编排、Ultracode 全力以赴模式、执行监控面板 |
| **S6** | Marketplace + 分发 | 复用 Plugin Daemon + 新品类 manifest 注册、前端商店页、安装/卸载/版本管理 |
| **S7** | 安全加固 + 生产运维 | 安全审计、性能压测、监控告警、managed-settings、容器化部署优化 |

## 与现有系统的关系

| 现有系统 | 演进策略 |
|----------|----------|
| Dify App 模型 (chatbot/agent/completion) | 并行共存；新 Agent 功能独立入口，不修改现有 App 逻辑 |
| 知识库 RAG (`core/rag/`) | 互补不替代；RAG 提供检索增强，Skills 提供指令注入 |
| 插件系统 (Plugin Daemon) | 直接复用；新品类作为扩展 manifest 类型 |
| MCP 双向连接 (`core/mcp/`) | 直接复用；SDK `mcp_servers` 桥接现有 MCPClient |
| 工具系统 (`core/tools/`) | 桥接；SDK `tools` 参数包装现有 Tool 基类实例 |
| Celery 任务体系 | 直接复用；Agent 定时执行新增 task 类型 |
| Workflow Engine (`core/workflow/`) | 目标形态允许保留管理/兼容层；当前路线图已完成 legacy Workflow 执行层大规模剥离，新动态工作流走 SDK 原生编排，任何旧引擎兼容范围需以当前代码和阶段 D 审计为准 |
