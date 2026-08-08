# 通用模块 — 核心运行时与编排基座

通用类模块构成 AgentForge 平台的核心运行时引擎，定义了用户意图从接收、分派、执行到管控的完整生命周期。本文档基于当前实际技术栈（Python 3.12 + Flask 3.1 + SQLAlchemy 2.0 + Celery 5.6）及 Claude Agent SDK Python 集成方案编写。

---

## 1. Agent SDK 运行时

将 Claude Agent SDK Python 的完整能力以编程接口嵌入应用后端，是 AgentForge 的核心执行引擎。

### 1.1 核心能力

| API | 用途 | 平台对应 |
|-----|------|----------|
| `query(prompt, options)` | 启动单次 Agent 任务循环，返回 async generator of `Message` | 每次对话/任务调用的执行入口 |
| `ClaudeSDKClient` | 连续会话客户端，支持 `interrupt`、`permission_mode` | 多轮对话场景的会话保持 |
| `ClaudeAgentOptions` | 配置 tools、mcp_servers、permission_mode、cwd、env、skills、max_turns、max_budget_usd、session_store、system_prompt | 通过 `AgentSoulConfig` 映射到 SDK options |
| `startup()` | 预热 SDK 进程/连接池 | 应用启动时由 Flask app factory 调用 |
| `tool()` 装饰器 | 定义自定义工具供 Agent 调用 | 平台内置工具和租户自定义工具注册 |
| `agents` 参数 | SubagentDefinition 列表 | Agent Roster 中的子代理编排 |
| `session_store` | 会话持久化适配器 | PostgreSQL 实现（`AgentRuntimeSession` 表） |

**消息类型体系（`Message` union）：**
- `UserMessage` — 用户输入
- `AssistantMessage` — 模型推理输出
- `ResultMessage` — 任务最终结果
- `TaskStartedMessage` / `TaskProgressMessage` — 进度反馈

**权限模式（`PermissionMode`）：**
- `default` — 标准确认
- `acceptEdits` — 自动接受编辑
- `plan` — 仅规划不执行
- `dontAsk` — 跳过低风险确认
- `bypassPermissions` — 仅限管控内部
- `auto` — 平台根据上下文自动选择

### 1.2 平台映射

| 平台能力 | 后端实现 | 前端实现 |
|----------|----------|----------|
| 对话执行 | Flask Controller → Service 层构建 `ClaudeAgentOptions` → 调用 `query()` | Next.js App Router 页面发起 SSE 连接 |
| 消息流推送 | `Response(generate(), mimetype='text/event-stream')` SSE 流式响应 | `EventSource` / `fetch` + ReadableStream 消费 SSE |
| 会话持久化 | `AgentRuntimeSession` 模型 → SQLAlchemy ORM → PostgreSQL | TanStack Query 缓存会话列表 |
| 进程预热 | `startup()` 在 Flask app_factory 初始化阶段调用 | — |
| 租户隔离 | 按 `tenant_id` 隔离 `cwd`/`env`；`AgentSoulEnvConfig` 注入环境变量 | — |
| 人机协作(HITL) | `pending_form_id` + `pending_tool_call_id` 暂停/恢复机制 | 前端表单渲染 + 用户审批 UI |
| 异步任务 | Celery worker 执行长时间 Agent 任务 | — |

### 1.3 与现有系统关系

**已有基础设施复用：**
- `Agent` 模型（`api/models/agent.py`）：含 `AgentKind`、`AgentScope`、`AgentSource` 枚举
- `AgentSoulConfig`（`api/models/agent_config_entities.py`）：Pydantic v2 完整 Agent 配置实体
- `AgentConfigSnapshot` / `AgentConfigDraft`：不可变版本快照 + 可编辑草稿
- `AgentRuntimeSession`：会话快照表，通过 `owner_type` 区分不同产品面
- `AgentDriveFile`：Agent 网盘 KV 索引

**桥接策略：**
- 现有 `AgentKind.DIFY_AGENT` 保留；新增 `CLAUDE_AGENT` 枚举值接入 Claude Agent SDK
- `AgentSoulConfig` 字段直接映射到 `ClaudeAgentOptions` 对应参数
- `AgentRuntimeSession.session_snapshot` 作为 SDK `session_store` 的 PostgreSQL 持久层
- Flask-Login `current_user` + `TenantAccountJoin` 权限链贯穿 Controller → Service → SDK 调用

### 1.4 市场化

高度适合。可交易制品包括 MCP Server 配置包、子代理模板、System Prompt 模板、权限策略模板、Agent 工作流模板（完整 `AgentSoulConfig` JSON）。

---

## 2. Commands 斜杠命令编排层

用户通过 `/name` 触发的编排入口，负责收集输入、分派 Agent 执行、汇总结果。

### 2.1 核心能力

- **斜杠命令触发**：用户输入 `/command-name` 激活预定义流程，支持 `$ARGUMENTS` 参数传递
- **三种命令类型**：直接执行型（单步工具调用）、Agent 编排型（多步 `query()` 调度）、Workflow 编排型（含用户审批门控）
- **Frontmatter 配置**：`description`、`model`、`allowed_tools`、`argument_hint` 控制行为
- **命名空间分组**：冒号分隔的层级命名（如 `dify:deploy`、`dify:review-changes`）
- **Command-Agent 协作**：Command 做编排（轻量模型），重活委托给 Agent（强模型）

### 2.2 平台映射

| 平台能力 | 后端实现 | 前端实现 |
|----------|----------|----------|
| 命令 CRUD | Flask-RESTX Resource + SQLAlchemy 模型 | Next.js 命令管理页 |
| 命令正文编辑 | Markdown 富文本存储 | Monaco Editor |
| 命名空间管理 | 冒号分隔存储 + 树形查询 | 树形目录组件 |
| 斜杠补全 | 前端本地模糊搜索 + 后端 `GET /commands?prefix=` | Jotai atom + 弹出菜单 |
| 审批门控 | Celery task 暂停 → 等待确认 → 恢复 | 审批表单弹窗 |

### 2.3 与现有系统关系

- `.claude/commands/` 目录结构作为命令定义参考范式
- 权限通过 `TenantAccountRole` 五级 RBAC 控制可见性和执行权
- 命令执行通过构建 `ClaudeAgentOptions` 传入 `query()`

### 2.4 市场化

非常适合。命令本质是带 frontmatter 的 Markdown 配置，体积小、自描述、可独立运行。需声明依赖（所需 Agent 和 Skill 引用）。

---

## 3. 子代理 Agents

带围栏的专职 Claude 子代理，通过约束创造可预测性。对应 SDK 的 `SubagentDefinition` 和 `agents` 参数。

### 3.1 核心能力

- **独立上下文隔离**：通过 `agents` 参数传入 `SubagentDefinition`，完成任务后只返回结果
- **最小权限控制**：`allowed_tools` / `disallowed_tools` 白黑名单限定工具范围
- **成本分层**：按任务复杂度选择 haiku/sonnet/opus 模型
- **跨会话记忆**：`session_store` + `AgentSoulMemoryConfig` 多级 memory
- **多触发模式**：主动触发或被动显式调用，支持后台运行与 `max_turns` 终止
- **三层架构**：Command（编排层）→ Agent（执行层）→ Skill（能力层）

### 3.2 平台映射

| 平台能力 | 后端实现 | 前端实现 |
|----------|----------|----------|
| Agent 身份管理 | `Agent` 模型 + `AgentScope`（ROSTER/WORKFLOW_ONLY） | Agent Roster 列表页 |
| 配置编辑 | `AgentSoulConfig` + `AgentConfigDraft` | Agent 可视化编辑器 |
| 版本管理 | `AgentConfigSnapshot`（不可变）+ `AgentConfigRevision`（审计） | 版本历史面板 |
| 安全策略 | `AgentSoulToolsConfig` + `PermissionMode` | 安全策略配置面板 |
| 成本仪表盘 | `max_budget_usd` + 执行日志聚合 | 使用量统计 |
| 调试会话 | `AgentDebugConversation`（per-account, per-draft_type） | Console Debug 面板 |

### 3.3 与现有系统关系

- `Agent` 表已定义 `AgentKind`/`AgentScope`/`AgentSource`/`AgentStatus` 完整生命周期
- `AgentSoulConfig` 字段直接映射为 `SubagentDefinition` 参数
- `WorkflowAgentNodeBinding` 保留对工作流中 Agent 节点的支持

### 3.4 市场化

高度适合。Agent 定义本质是结构化的 `AgentSoulConfig` JSON，按领域专家型/受限执行者型/批量研究型分类展示。

---

## 4. Settings 多层级配置管控

横切控制面，治理所有模块的权限、环境变量、钩子和行为边界。

### 4.1 核心能力

- **多层级合并**：平台强制（managed）→ 项目团队 → 项目个人 → 用户全局，deny 不可被下层解除
- **工具权限**：`allow` / `deny` / `ask` 三态匹配语法
- **环境变量注入**：`AgentSoulEnvConfig.variables` + `secret_refs` 向 Agent 运行时注入
- **生命周期钩子**：在配置中声明事件处理器
- **MCP 服务器治理**：按租户管控 MCP Server 注册、启停和访问权限

### 4.2 平台映射

| 平台能力 | 后端实现 | 前端实现 |
|----------|----------|----------|
| 平台管理员配置 | `DifyConfig`（Pydantic BaseSettings）+ 环境变量 | 管理后台设置页 |
| 租户级配置 | `AgentSoulConfig` 中的各子配置项 | 项目设置面板 |
| 用户个人配置 | `Account` 关联偏好设置 | 个人设置页 |
| 权限规则构建 | `AgentSoulToolsConfig` + RBAC | 可视化规则构建器 |
| 凭证管理 | `AgentSoulModelCredentialRef` | 凭证配置表单 |

### 4.3 与现有系统关系

- `DifyConfig`（Pydantic BaseSettings）：环境变量驱动的全局配置
- `TenantAccountRole` 五级 RBAC 控制谁能修改哪一级配置
- 密钥隔离：`credential_ref` 只存引用 ID，运行时从凭证服务获取实际值

### 4.4 市场化

中等偏高。可作为配置模板分享：权限预设、安全合规基线、CI/CD Hook 套件等。managed 级别不适合市场流通。

---

## 5. 平台功能特性集

涵盖文件管理、模型策略、内置技能、CI/CD 集成等运行时增强能力。

### 5.1 核心能力

- **文件检查点与回退**：`AgentDriveFile` KV 索引 + 版本快照
- **模型策略配置**：`max_turns`、`max_budget_usd`、Fast Mode、Advisor 双模型验证
- **内置技能**：预装 code-review / simplify / init 等高频技能
- **结构化输出**：`DeclaredOutputType` + children 树定义输出 Schema
- **人机协作表单**：`AgentSoulHumanConfig`（contacts + tools 配置）
- **会话恢复**：`AgentRuntimeSession` 表 + status 管理

### 5.2 平台映射

| 平台能力 | 后端实现 | 前端实现 |
|----------|----------|----------|
| 文件检查点 | `AgentDriveFile` KV + `value_owned_by_drive` 生命周期控制 | 时间线面板 |
| 模型策略 | `AgentSoulModelSettings`（temperature, top_p, max_tokens） | 会话配置面板 |
| 技能目录 | `AgentDriveFile.is_skill=True` + `skill_metadata` | 技能卡片列表 |
| 结构化输出 | `DeclaredOutputChildConfig` 树形定义 | 输出 Schema 编辑器 |
| 文件上传 | `AgentSoulFilesConfig` + `FileTransferMethod` | 文件上传组件 |

### 5.3 与现有系统关系

- `AgentDriveFile` 表已实现 path-like KV 索引
- Celery 5.6 任务调度支持长时间任务异步化
- Flask SSE 流式响应已有成熟实现

### 5.4 市场化

偏低，主要作为平台基础能力层。衍生制品：模型策略模板、技能包、输出 Schema 模板。
