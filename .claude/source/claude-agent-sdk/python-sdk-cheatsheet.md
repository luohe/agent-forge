# Claude Agent SDK Python 速查表

> 本文件是 `docs/action/API文档/python.md` 的轻量摘要。写真实 SDK 调用代码前，必须按 `python-sdk-index.md` 回源文档确认精确签名。

## 1. 入口选择

### `query()`

适合一次性任务。默认每次创建新 session，除非通过 `ClaudeAgentOptions` 传 `continue_conversation=True` 或 `resume`。

签名位置：源文档约 62 行。

```python
async def query(
    *,
    prompt: str | AsyncIterable[dict[str, Any]],
    options: ClaudeAgentOptions | None = None,
    transport: Transport | None = None,
) -> AsyncIterator[Message]
```

### `ClaudeSDKClient`

适合连续会话、交互应用、response-driven flow、interrupt、显式 lifecycle。

签名位置：源文档约 445 行。

常用方法：

- `connect(prompt=None)`
- `query(prompt, session_id="default")`
- `receive_messages()`
- `receive_response()`
- `interrupt()`
- `set_permission_mode(mode)`
- `set_model(model)`
- `rewind_files(user_message_id)`
- `get_mcp_status()`
- `reconnect_mcp_server(server_name)`
- `toggle_mcp_server(server_name, enabled)`
- `stop_task(task_id)`
- `disconnect()`

注意：迭代消息时不要用 `break` 提前退出，避免 asyncio cleanup 问题；用 flag 让迭代自然完成。

## 2. `ClaudeAgentOptions` 高频字段

源文档约 769 行。

常用字段：

- `tools`: 工具配置，可用 Claude Code 默认 tools preset。
- `allowed_tools`: 自动批准的工具；不是工具限制。
- `disallowed_tools`: 拒绝工具或 scoped deny rule。
- `system_prompt`: system prompt，可传 string、preset 或 file。
- `mcp_servers`: MCP server config 或 config path。
- `strict_mcp_config`: 只使用传入 MCP 配置，忽略项目/用户/插件/connector。
- `permission_mode`: 工具权限模式。
- `continue_conversation`: 继续最近会话。
- `resume`: resume 指定 session。
- `session_id`: 指定 UUID session id。
- `max_turns`: 最大 agentic turns。
- `max_budget_usd`: 客户端成本估算上限。
- `permission_prompt_tool_name`: permission prompt MCP tool name。
- `cwd`: 当前工作目录。
- `env`: 注入 CLI 子进程环境变量。
- `can_use_tool`: permission callback。
- `hooks`: SDK hook 配置。
- `include_partial_messages`: 包含 partial streaming events。
- `include_hook_events`: 包含 hook lifecycle events。
- `forward_subagent_text`: 转发子代理文本和 thinking；消费端未支持嵌套 transcript 时保持关闭。
- `agents`: programmatic subagents。
- `skills`: 给 session 启用 skills；若同时传 `tools`，需包含 `Skill`。
- `sandbox`: sandbox 配置。
- `plugins`: 本地 plugin。
- `effort`: thinking effort。
- `session_store`: 外部 session transcript mirror。
- `task_budget`: API-side token budget。

## 3. 权限

### PermissionMode

源文档约 1158 行。

```python
PermissionMode = Literal[
    "default",
    "acceptEdits",
    "plan",
    "dontAsk",
    "bypassPermissions",
    "auto",
]
```

含义：

- `default`: 标准权限行为。
- `acceptEdits`: 自动接受文件编辑。
- `plan`: 规划模式，探索但不编辑。
- `dontAsk`: 未预批准的一律拒绝，不弹出 prompt。
- `bypassPermissions`: 绕过权限检查；谨慎使用。
- `auto`: 模型分类器批准或拒绝 permission prompts。

### CanUseTool

源文档约 1187 行。

```python
CanUseTool = Callable[[str, dict[str, Any], ToolPermissionContext], Awaitable[PermissionResult]]
```

只有权限流落到 prompt 时调用。已被 `allowed_tools`、settings allow rule 或 permission mode 批准的工具不会调用它。若要 gate every tool call，使用 `PreToolUse` hook。`claude-agent-sdk>=0.2.140` 已支持 string prompt 并在 callback 期间保持控制通道打开，不需要 dummy hook；交互式多轮仍优先使用长期 `ClaudeSDKClient`。callback 可并发，应用必须按 `context.tool_use_id` 关联并处理协程取消。

### PermissionResult

- `PermissionResultAllow`: `behavior="allow"`，可带 `updated_input`、`updated_permissions`。
- `PermissionResultDeny`: `behavior="deny"`，可带 `message`、`interrupt`。

## 4. MCP

### `tool()` decorator

源文档约 107 行。用于定义 type-safe MCP tools。

### `create_sdk_mcp_server()`

源文档约 192 行。用于创建 SDK MCP server。

### MCP server config

源文档约 1414 行。

MCP server config union：

- `McpStdioServerConfig`: `command`, optional `args`, optional `env`。
- `McpSSEServerConfig`: `url`, optional `headers`。
- `McpHttpServerConfig`: `url`, optional `headers`。
- `McpSdkServerConfig`: in-process SDK MCP server instance。

`ClaudeSDKClient.get_mcp_status()` 返回 `McpStatusResponse`。

## 5. Messages

源文档约 1539 行。

`Message` union：

- `UserMessage`
- `AssistantMessage`
- `SystemMessage`
- `ResultMessage`
- `StreamEvent`
- `RateLimitEvent`

### UserMessage

字段：

- `content`
- `uuid`
- `parent_tool_use_id`
- `tool_use_result`

### AssistantMessage

字段：

- `content`
- `model`
- `parent_tool_use_id`
- `error`
- `usage`
- `message_id`
- `stop_reason`
- `session_id`
- `uuid`

### ResultMessage

字段包括：

- `subtype`
- `duration_ms`
- `duration_api_ms`
- `is_error`
- `num_turns`
- `session_id`
- `stop_reason`
- `total_cost_usd`
- `usage`
- `result`
- `structured_output`
- `permission_denials`
- `deferred_tool_use`
- `errors`
- `terminal_reason`

## 6. Errors

源文档约 1911 行。

- `ClaudeSDKError`: SDK error base。
- `CLINotFoundError`: Claude Code CLI 未安装或找不到。
- `CLIConnectionError`: 连接 Claude Code 失败。
- `ProcessError`: Claude Code process 失败，含 `exit_code`、`stderr`。
- `ResultError`: 0.2.140+ 的终态错误；继承 `ProcessError`，携带 `subtype`、`errors`、`result`、`api_error_status`、`terminal_reason`、`session_id`。
- `CLIJSONDecodeError`: JSON 解析失败。

注意：SDK 会先 yield 终态 `ResultMessage`，随后可能抛 `ResultError`；消费端必须避免为同一次失败发送两个 terminal。

## 7. Hooks

源文档约 1978 行。

HookEvent：

- `PreToolUse`
- `PostToolUse`
- `PostToolUseFailure`
- `UserPromptSubmit`
- `Stop`
- `SubagentStop`
- `PreCompact`
- `Notification`
- `SubagentStart`
- `PermissionRequest`

HookCallback：

```python
HookCallback = Callable[[HookInput, str | None, HookContext], Awaitable[HookJSONOutput]]
```

HookJSONOutput 可包含：

- `decision`: 如 `"block"`
- `systemMessage`
- `hookSpecificOutput`

## 8. Dify / AgentForge 使用建议

### 一次性后台任务

优先考虑 `query()`：

- API surface diff
- docs summary
- one-off analysis

### 交互式 Agent session

优先考虑 `ClaudeSDKClient`：

- AgentForge chat/session runtime
- WebSocket/SSE streaming
- permission prompt interaction
- interrupt/cancel/resume

### Runtime 安全默认值

- `permission_mode="plan"` 用于只读规划。
- 生产 runtime 不使用 `bypassPermissions`。
- 用 `cwd` 限定 session 工作目录。
- 用 `env` 注入最小白名单。
- 用 `disallowed_tools` / hooks / backend policy 保护高危操作。
- `can_use_tool` 不是所有工具调用的全局 gate；需要全量拦截时用 `PreToolUse` hook。

## 9. 需要回源确认的事项

- 精确函数签名。
- `ClaudeAgentOptions` 全字段和默认值。
- session_store 行为。
- sandbox 行为。
- hook input subclasses。
- tool input/output typed dicts。
- 当前 SDK 版本与文档是否一致。
