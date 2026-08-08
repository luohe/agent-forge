# 能力模块 — 感知-连接-控制能力层

能力层涵盖 Agent 与外部世界交互的核心扩展机制。LSP 提供 IDE 级语义代码理解，MCP 提供标准化外部工具连接协议，Hooks 提供生命周期事件的自动化拦截与响应。三者共性：声明式配置、连接池管理和多租户资源隔离。

---

## 1. LSP 语言服务器

通过 Language Server Protocol 为 Agent 提供 IDE 级语义代码理解能力。

### 1.1 核心能力

- 语义级代码理解：通过 AST 和类型系统实现精确跳转定义、查找引用、悬停信息
- 实时类型诊断：编辑后立即检测类型错误和语义冲突
- 精确重构：语义级重命名，不误改注释和字符串中的同名标识符
- 多语言支持：按需挂载目标语言的 Language Server
- 自动路由：按文件扩展名和 workspace 配置分发请求到对应语言服务器

### 1.2 平台映射

| 层级 | 职责 |
|------|------|
| 项目设置页 | 语言服务器开关列表，按语言分组 |
| 会话生命周期管理 | Agent session 启动时按配置拉起 LSP 进程，结束后回收 |
| LSP 状态面板 | 展示启动耗时、内存占用、索引进度 |
| 进程池隔离 | 每个用户会话管理独立的 LSP Server 进程池，按租户隔离 |

### 1.3 与现有系统关系

当前平台尚未实现 LSP 子系统。该模块为目标形态规划，实现依赖前置条件：

- Agent session 的 cwd/env 隔离机制就绪
- 容器化或沙箱化进程管理能力
- Claude Agent SDK 支持自定义 tool 暴露 LSP 能力（如 `textDocument/definition` 作为 tool）

### 1.4 市场化

低。LSP 是基础设施能力，不适合直接交易。可衍生品类：语言支持插件包。

---

## 2. MCP 外部工具连接

Model Context Protocol 是 Agent 连接外部能力的标准化协议层。当前平台已有完整的 MCP client/server 实现，是能力模块的核心复用点。

### 2.1 核心能力

- 双向协议支持：平台既是 MCP Client（连接外部服务器）也是 MCP Server（对外暴露 App）
- 双传输通道：SSE（`core/mcp/client/sse_client.py`）和 Streamable HTTP（`core/mcp/client/streamable_client.py`）
- 协议版本协商：支持 `2024-11-05`、`2025-03-26`、`2025-06-18` 三个版本
- 结构化输出：`2025-06-18` 协议引入 `outputSchema` + `structuredContent`
- 请求头变量展开：`{{ request.headers.X }}` 模板动态注入认证
- SSRF 防护：所有出站连接通过 SSRF 代理
- 统一工具体系：`MCPTool` 作为四大工具类型之一接入 `Tool(ABC)` 基类

### 2.2 当前实现架构

```
core/mcp/
├── client/
│   ├── sse_client.py          # SSE 传输
│   └── streamable_client.py   # Streamable HTTP 传输
├── server/
│   └── streamable_http.py     # MCP Server 端（暴露 App 为 MCP 工具）
├── session/
│   ├── base_session.py        # 会话基类
│   └── client_session.py      # 客户端会话管理
├── auth/
│   └── auth_flow.py           # OAuth 认证流程
├── mcp_client.py              # 入口（自动传输检测 + fallback）
├── auth_client.py             # 带认证重试的 Client
├── types.py                   # 1353 行协议类型（Pydantic v2）
├── entities.py                # 业务实体
├── error.py                   # MCPConnectionError / MCPAuthError
└── utils.py                   # SSRF 代理工具函数

controllers/mcp/               # Blueprint（/mcp 路由前缀）
└── mcp.py                     # POST /mcp/server/<server_code>/mcp
```

### 2.3 四大工具类型统一体系

| 类型 | 实现类 | 来源 |
|------|--------|------|
| Builtin | `BuiltinTool` | 平台预置 |
| Custom API | `ApiTool` | 用户 OpenAPI/Swagger 导入 |
| Plugin | `PluginTool` | Plugin Daemon（Go 服务） |
| MCP | `MCPTool` | MCP 协议连接的外部服务器 |

### 2.4 与 Claude Agent SDK 的映射

SDK `ClaudeAgentOptions.mcp_servers` 支持四种配置：

| SDK 配置类型 | 当前平台对应 |
|-------------|-------------|
| `McpStdioServerConfig` | 目标态（需 cwd/env 隔离就绪） |
| `McpSSEServerConfig` | 已实现：`core/mcp/client/sse_client.py` |
| `McpHttpServerConfig` | 已实现：`core/mcp/client/streamable_client.py` |
| `McpSdkServerConfig` | 目标态（in-process SDK MCP server） |

平台核心职责：将管理界面配置的 MCP 服务器信息转换为 SDK 可消费的 `mcp_servers` 配置，同时注入租户隔离、认证、SSRF 防护等企业级能力。

### 2.5 平台映射

| 层级 | 职责 |
|------|------|
| MCP 管理界面 | 表单 CRUD，按租户隔离存储 |
| 工具发现 | 连接后自动 `list_tools()`，展示工具列表和参数 schema |
| 权限控制 | 三层收紧：租户管理员 → 项目级 → Agent 级 |
| 认证管理 | OAuth flow、请求头模板注入、SSO Token 转发 |
| MCP Server 模式 | 暴露 App 为 MCP Server（`/mcp/server/<code>/mcp`） |
| 连接池管理 | 按租户独立连接池，会话结束时 `ExitStack` 清理 |

### 2.6 市场化

高。MCP 配置包天然可分发，按场景分类：浏览器自动化、文档获取、数据库连接、API 网关、开发工具、监控告警等。

---

## 3. 生命周期钩子 Hooks

Agent 生命周期事件的自动化响应器，在关键执行节点注入拦截逻辑。

### 3.1 核心能力

Claude Agent SDK 提供 10 个 Hook 事件点：

| 事件 | 时机 | 典型用途 |
|------|------|---------|
| `PreToolUse` | 工具调用前 | 危险操作拦截、参数审计 |
| `PostToolUse` | 工具调用后 | 结果审计、日志记录 |
| `PostToolUseFailure` | 工具调用失败 | 错误告警、降级策略 |
| `UserPromptSubmit` | 用户提交 prompt | 输入过滤、合规检查 |
| `Stop` | Agent 停止 | 清理资源、生成摘要 |
| `SubagentStop` | 子 Agent 停止 | 子任务汇总 |
| `SubagentStart` | 子 Agent 启动 | 资源配额检查 |
| `PreCompact` | 上下文压缩前 | 保护关键信息 |
| `Notification` | Agent 发出通知 | 消息路由、告警分发 |
| `PermissionRequest` | 权限请求 | 自定义审批流 |

Hook 回调签名：

```python
HookCallback = Callable[[HookInput, str | None, HookContext], Awaitable[HookJSONOutput]]
```

### 3.2 与现有系统关系

| 现有组件 | 状态 | 与 Hooks 的关系 |
|----------|------|----------------|
| `controllers/trigger/webhook.py` | 运行中 | 可作为 Hook `http` 处理器目标 |
| `controllers/trigger/trigger.py` | 运行中 | Plugin trigger endpoint |
| `core/trigger/trigger_manager.py` | 已移除（stub） | 需由 AgentForge event system 替代 |
| Plugin Daemon trigger | 运行中 | 可桥接到 Hook 事件 |

演进路径：将现有 webhook/trigger 作为 Hook 的 `http` 处理器，新增 `command`（脚本）、`prompt`（AI 判断）、`agent`（子代理）三种处理器类型。

### 3.3 平台映射

| 层级 | 职责 |
|------|------|
| Hook 编排 UI | 从 10 个事件中选择触发点、配置 matcher 和处理器 |
| Matcher 机制 | 按工具名正则过滤 |
| 处理器类型 | `command`/`prompt`/`agent`/`http` |
| 预置安全模板 | 一键启用：禁止危险命令、限制网络、文件审计 |
| 审计日志 | 结构化展示触发历史、决策结果、耗时 |
| 多层覆盖 | 组织强制 → 项目级 → Agent 级，逐级可覆盖 |

### 3.4 市场化

高。可分发 Hook 模板集合：安全策略包、审计合规包、CI/CD 集成包、自动化通知包、成本控制包。

---

## 模块间协同

```
┌──────────────────────────────────────────────────────────┐
│                    Agent Session                          │
│                                                          │
│  ┌─────────┐    ┌─────────────────┐    ┌─────────────┐  │
│  │  LSP    │    │      MCP        │    │   Hooks     │  │
│  │ textDoc/│    │ MCPClient       │    │ PreToolUse  │──── 拦截 MCP 工具调用
│  │ definition   │ ├─ SSE          │    │ PostToolUse │  │
│  │ references   │ ├─ Streamable   │    │ Stop        │  │
│  │         │    │ MCPServer       │    │             │  │
│  └────┬────┘    └────────┬────────┘    └──────┬──────┘  │
│       │                  │                    │          │
│       ▼                  ▼                    ▼          │
│  ┌───────────────────────────────────────────────────┐   │
│  │       Claude Agent SDK (mcp_servers + hooks)      │   │
│  └───────────────────────────────────────────────────┘   │
└──────────────────────────────────────────────────────────┘
```

- LSP 能力可通过 MCP 协议暴露给 Agent（LSP Server 包装为 MCP Server）
- Hooks 可拦截 MCP 工具调用（`PreToolUse` 匹配 MCP 工具名）
- 三者共享租户隔离和会话生命周期管理

---

## 实现优先级

| 子模块 | 当前状态 | 优先级 | 依赖项 |
|--------|---------|--------|--------|
| MCP Client | 已实现 | P0 — 核心复用 | 无 |
| MCP Server | 已实现 | P0 — 核心复用 | 无 |
| MCP 管理界面 | 已实现 | P0 — 核心复用 | 无 |
| Hooks 基础事件 | 依赖 SDK 集成 | P1 — 安全必需 | Agent SDK runtime |
| Hooks 可视化编排 | 未实现 | P2 | Hooks 基础事件 |
| LSP 进程管理 | 未实现 | P3 — 长期规划 | session cwd/env 隔离 |
