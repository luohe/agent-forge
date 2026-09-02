# Agent SDK MVP — 产品需求文档 (PRD)

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 已确认 | 日期: 2026-08-09）

## 关联文档

- 总体规划: [roadmap](../../00-总体规划/roadmap.md)（阶段 C 产物）
- 需求来源: [post-deletion-debt](../../01-需求池/post-deletion-debt.md)
- 决策记录: [架构决策](./10-agent-sdk-mvp-architecture-decisions.md)
- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)
- 领域建模: [agent-sdk-mvp-domain-model](./04-agent-sdk-mvp-domain-model.md)
- 代码架构设计: [agent-sdk-mvp-codebase-design](./04-agent-sdk-mvp-codebase-design.md)
- 接口契约: [agent-session-api](./05-agent-session-api.md)（草稿）

## 1. 背景与目标

### 1.1 背景

AgentForge 平台已完成 Dify legacy 执行层（Agent Runtime + Workflow Engine）的剥离，保留了多租户 RBAC、知识库/RAG、MCP 双向通信、插件系统、Celery 异步任务、文件存储等生产级基座。

Claude Agent SDK（Python 版）提供了 Agent 会话管理、工具编排、子代理、streaming、权限控制等能力，但其架构本质是 **Claude Code CLI 的 subprocess 封装**，而非直接 HTTP API client。

### 1.2 MVP 目标

实现**最小闭环**：

```
用户通过 Web UI 发起对话 → 后端创建 Claude Agent Session → Agent 使用工具执行任务 → 结果实时 streaming 返回前端
```

### 1.3 成功标准

- 登录用户可创建 Agent 对话并收到 streaming 回复
- Agent 能调用至少一种工具（知识库检索 或 MCP 工具）
- 多租户隔离：不同 tenant 的 session 互不可见
- 成本可控：单 session 有 budget 上限
- API 启动后 5s 内可接受请求（不因 SDK 初始化阻塞）

### 1.4 非目标（推到阶段 E）

- Skills / Rules / Memory 系统
- Agent Teams / 多代理协作
- 自定义 Agent Definition 管理 UI
- Plugin 市场中的 Agent 插件
- 定时调度 / Cron 触发
- Webhook Trigger → Agent 链路
- 完整的对话历史管理 UI

---

## 2. 用户角色

| 角色 | 说明 |
|------|------|
| **Tenant Admin** | 工作空间管理员，配置 Agent 的可用工具和预算限制 |
| **Editor** | 创建和调试 Agent，配置 system prompt 和工具集 |
| **Normal User** | 通过 Web UI 与 Agent 对话 |
| **End User** | 通过 Service API / 嵌入页面与 Agent 对话（API Token 鉴权） |

---

## 3. 用户故事

### US-1: 创建 Agent 应用

**作为** Editor，**我想** 创建一个 Agent 应用并配置其 system prompt、模型、工具集，**以便** 用户可以与之对话。

验收条件：
- 可选择模型（sonnet / opus / haiku）
- 可编写 system prompt
- 可选择启用的工具（知识库检索、MCP 工具）
- 可设置 max_turns 和 budget 上限
- 配置保存到数据库

### US-2: 对话交互

**作为** Normal User，**我想** 在 Web UI 中与 Agent 实时对话，**以便** 获得 AI 辅助。

验收条件：
- 输入消息后实时看到 streaming 回复
- 可看到 Agent 正在调用的工具名称和状态
- 对话支持多轮上下文
- 可随时中断 Agent 执行

### US-3: 知识库工具

**作为** Normal User，**我想** Agent 能检索知识库回答问题，**以便** 获得基于企业文档的准确回答。

验收条件：
- Agent 可自动判断何时调用知识库检索
- 检索结果作为 context 注入回答
- 引用来源可追溯（文档名 + 片段）

### US-4: MCP 工具

**作为** Editor，**我想** 给 Agent 配置 MCP Server 的工具，**以便** Agent 能调用外部服务能力。

验收条件：
- 可从已注册的 MCP Server 中选择工具
- Agent 调用 MCP 工具时展示工具名和参数
- 工具调用结果正确返回给 Agent

### US-5: 多租户隔离

**作为** Tenant Admin，**我想** 确保不同工作空间的 Agent 会话互相隔离，**以便** 数据安全。

验收条件：
- Session 绑定 tenant_id，跨 tenant 不可访问
- Agent 的 cwd 和 env 按 tenant 隔离
- 知识库工具只能检索本 tenant 的 dataset

### US-6: Service API 接入

**作为** End User（外部系统），**我想** 通过 API Key 调用 Agent 对话接口，**以便** 将 Agent 能力嵌入其他系统。

验收条件：
- 提供 `/v1/agent/chat-messages` streaming API
- API Key 鉴权，绑定特定 Agent App
- 返回格式兼容现有 Dify Service API 结构

---

## 4. 功能范围

### 4.1 MVP 包含

| 模块 | 功能 |
|------|------|
| **Agent App CRUD** | 创建/编辑/删除/列表 Agent 应用 |
| **Agent Config** | system prompt、model、max_turns、budget、tool 选择 |
| **Session Management** | 创建/继续/列表/删除对话 session |
| **Chat API** | streaming 对话接口（Console + Service API） |
| **Tool: Knowledge Retrieval** | 基于现有 RAG pipeline 的知识库检索工具 |
| **Tool: MCP** | 复用现有 MCP Client 调用注册的 MCP Server 工具 |
| **Adapter Layer** | Claude Agent SDK ↔ 多租户 Web 服务的适配层 |
| **Cost Tracking** | 单 session / 单 tenant 的 token 用量追踪 |

### 4.2 MVP 不包含

| 模块 | 原因 |
|------|------|
| 子代理编排 | 复杂度高，阶段 E |
| Skills/Rules/Memory | 需要独立设计，阶段 E |
| Agent Teams | 需要编排系统，阶段 E |
| Workflow 触发 | 已删除，需重设计 |
| Webhook → Agent | 依赖 Trigger 重构 |
| Plugin Agent Strategy | 依赖 Plugin 协议扩展 |
| 文件上传/下载工具 | 非 MVP 核心 |
| 代码执行/Sandbox 工具 | 安全风险高，后续迭代 |

---

## 5. 核心架构约束

### 5.1 SDK 架构影响

Claude Agent SDK 通过 subprocess 与 Claude Code CLI 通信。这意味着：

| 约束 | 影响 | 应对策略 |
|------|------|----------|
| 每个 session 是独立 CLI 进程 | 资源消耗较高 | 进程池 + session 复用 + 超时回收 |
| 依赖本地 `claude` CLI | 部署时需预装 CLI | Docker 镜像内置 CLI |
| 无内置连接池 | 并发需自行管理 | Adapter 层管理并发上限 |
| system prompt 有长度限制 | Linux ~128KB | 大 prompt 用 SystemPromptFile |

### 5.2 安全约束

- Agent 的 `cwd` 必须按 tenant 隔离（`/data/tenants/{tenant_id}/`）
- `permission_mode` 生产环境不得使用 `bypassPermissions`
- `disallowed_tools` 必须屏蔽危险操作（rm -rf、git push 等）
- MCP 工具调用需经过 tenant 权限验证
- 知识库检索强制过滤 `tenant_id`

### 5.3 性能约束

- 首 token 延迟 < 3s（不含模型推理时间）
- 单 tenant 并发 session 上限：可配置（默认 10）
- Session 空闲超时：可配置（默认 30min）
- 单 session token budget：可配置（默认 $5）

---

## 6. API 概要设计

### 6.1 Console API（管理后台）

```
POST   /console/api/agent-apps                    创建 Agent App
GET    /console/api/agent-apps                    列表
GET    /console/api/agent-apps/{id}               详情
PUT    /console/api/agent-apps/{id}               更新配置
DELETE /console/api/agent-apps/{id}               删除

POST   /console/api/agent-apps/{id}/chat-messages 发送消息(streaming)
POST   /console/api/agent-apps/{id}/chat-messages/{task_id}/stop 中断
GET    /console/api/agent-apps/{id}/conversations 会话列表
DELETE /console/api/agent-apps/{id}/conversations/{conv_id} 删除会话
GET    /console/api/agent-apps/{id}/conversations/{conv_id}/messages 消息历史
```

### 6.2 Service API（外部接入）

```
POST   /v1/agent/chat-messages                   发送消息(streaming)
POST   /v1/agent/chat-messages/{task_id}/stop    中断
GET    /v1/agent/conversations                   会话列表
GET    /v1/agent/conversations/{conv_id}/messages 消息历史
DELETE /v1/agent/conversations/{conv_id}          删除会话
```

### 6.3 Streaming 响应格式

采用 SSE (Server-Sent Events)，事件类型：

```
event: message          # Agent 文本回复片段
event: tool_call        # 工具调用开始
event: tool_result      # 工具调用结果
event: thinking         # Agent 思考过程（可选）
event: message_end      # 消息结束，含 usage 统计
event: error            # 错误事件
```

---

## 7. 数据模型变更

### 7.1 新增/复用 Model

| Model | 说明 | 策略 |
|-------|------|------|
| `App` (type='agent') | Agent 应用 | 复用现有 App 模型，新增 type 值 |
| `AgentConfig` | Agent 配置（prompt/model/tools/budget） | 新增 |
| `AgentSession` | Agent 会话 session | 新增，关联 SDK session_id |
| `Conversation` | 对话记录 | 复用现有模型 |
| `Message` | 消息记录 | 复用现有模型，扩展 content 类型 |

### 7.2 AgentConfig 字段

```
id, app_id, tenant_id
system_prompt, model_name, fallback_model
max_turns, max_budget_usd, effort
enabled_tools (JSON: [{type, config}])
mcp_servers (JSON: [{server_id, enabled_tools}])
knowledge_datasets (JSON: [dataset_id, ...])
permission_mode, disallowed_tools (JSON)
created_at, updated_at
```

### 7.3 AgentSession 字段

```
id, app_id, tenant_id, account_id / end_user_id
sdk_session_id (UUID, 对应 Claude SDK session)
status (active / completed / error / timeout)
total_tokens, total_cost_usd
created_at, updated_at, last_active_at
```

---

## 8. 依赖与前置条件

| 依赖 | 状态 | 说明 |
|------|------|------|
| Claude Code CLI | 需安装 | Docker 镜像中预装 |
| Anthropic API Key | 需配置 | 环境变量 `ANTHROPIC_API_KEY` |
| 现有 RBAC 系统 | 已就绪 | 直接复用 |
| 现有知识库 | 已就绪 | 封装为 MCP Tool |
| 现有 MCP Client | 已就绪 | 直接复用 |
| PostgreSQL | 已就绪 | 新增 migration |
| Redis | 已就绪 | session 状态缓存 |

---

## 9. 里程碑

| 里程碑 | 内容 | 预期产出 |
|--------|------|----------|
| M1 | Adapter 层 + 基础 Chat API | 可通过 API 与 Agent 对话（纯文本） |
| M2 | 知识库检索工具接入 | Agent 可调用知识库回答问题 |
| M3 | MCP 工具接入 | Agent 可调用 MCP Server 工具 |
| M4 | Web UI 对话页面 | 前端完整对话体验 |
| M5 | Service API + 多租户加固 | 外部接入 + 安全验证 |

---

## 10. 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|----------|
| CLI subprocess 模型资源消耗高 | 单机并发受限 | 进程池 + 超时回收 + 水平扩展 |
| SDK 依赖本地 CLI 安装 | 部署复杂度 | Docker 镜像统一打包 |
| Agent 行为不可控 | 安全风险 | permission_mode=plan + disallowed_tools + hooks |
| 首 token 延迟 | 用户体验 | 预热进程池 + streaming 立即反馈 |
| SDK 版本更新 | 兼容性 | Adapter 层隔离，pin 版本 |
| 多租户 cwd 隔离 | 数据泄露 | 强制路径前缀 + sandbox |

---

## 11. 开放问题

| # | 问题 | 待决策 |
|---|------|--------|
| 1 | SDK subprocess 模型 vs 直接 Anthropic API | 是否绕过 SDK 直接调用 Messages API + 手动 tool loop？性能更好但失去 SDK 的工具生态 |
| 2 | App 模型复用 vs 新建 | Agent App 是复用现有 `App` 模型（加 type='agent'）还是独立建模？ |
| 3 | Session 存储 | 使用 SDK 内置 session_store 还是完全自管理？ |
| 4 | 知识库工具封装形式 | 封装为 in-process MCP Tool 还是独立 MCP Server 进程？ |
| 5 | 前端复用度 | 对话 UI 复用现有 chat 组件还是重写？ |
