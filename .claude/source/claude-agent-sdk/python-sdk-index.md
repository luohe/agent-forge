# Claude Agent SDK Python 文档索引

本索引用于避免每次 Agent SDK 任务完整读取大文档。

源文档：

```text
docs/action/API文档/python.md
```

源文档规模：约 3477 行；当前副本于 2026-09-07 从官方 `https://code.claude.com/docs/en/agent-sdk/python.md` 获取。

## 使用策略

1. Agent SDK 相关任务先读本索引。
2. 常见概念先读 `python-sdk-cheatsheet.md`。
3. 只有需要精确签名或行为时，才按关键词读取源文档相关片段。
4. 不要一次性读取完整 `docs/action/API文档/python.md`。
5. 如果索引/速查和源文档冲突，以源文档片段为准，并记录 open question。

## 章节索引

| 主题                     | 行号 | 关键词                                                           | 何时读取                                                     |
| ------------------------ | ---: | ---------------------------------------------------------------- | ------------------------------------------------------------ |
| 安装                     |    9 | Installation                                                     | SDK 依赖和安装方式                                           |
| query vs ClaudeSDKClient |   21 | `query()` / `ClaudeSDKClient`                                    | 选择一次性调用还是连续会话                                   |
| query 函数               |   43 | `query(`                                                         | 设计单次任务调用入口                                         |
| tool decorator           |   88 | `tool()`                                                         | 定义 SDK MCP/custom tool                                     |
| create_sdk_mcp_server    |  165 | `create_sdk_mcp_server`                                          | 进程内 MCP server                                            |
| sessions API             |  231 | `list_sessions` / `get_session_messages`                         | session 列表、消息、信息、标签                               |
| ClaudeSDKClient          |  432 | `ClaudeSDKClient`                                                | 连续会话、interrupt、MCP status、permission mode             |
| ClaudeAgentOptions       |  747 | `ClaudeAgentOptions`                                             | options、tools、mcp、permission、cwd、env、skills、sandbox   |
| settings sources         |  922 | `SettingSource`                                                  | settings 加载和 CI 一致性                                    |
| AgentDefinition          | 1038 | `AgentDefinition`                                                | programmatic subagents                                       |
| PermissionMode           | 1080 | `PermissionMode`                                                 | default、acceptEdits、plan、dontAsk、bypassPermissions、auto |
| CanUseTool               | 1109 | `CanUseTool`                                                     | SDK permission callback                                      |
| PermissionResult         | 1161 | `PermissionResult`                                               | allow/deny callback return                                   |
| MCP server config        | 1372 | `McpServerConfig`                                                | stdio/SSE/HTTP/SDK MCP 配置                                  |
| Message types            | 1461 | `Message` / `UserMessage` / `AssistantMessage` / `ResultMessage` | streaming/event mapping                                      |
| StreamEvent              | 1631 | `StreamEvent`                                                    | partial streaming                                            |
| Task messages            | 1721 | `TaskStartedMessage` / `TaskProgressMessage`                     | background task events                                       |
| Content blocks           | 1814 | `TextBlock` / `ToolUseBlock` / `ToolResultBlock`                 | assistant content parsing                                    |
| Error types              | 1869 | `CLINotFoundError` / `ProcessError` / `ResultError`              | 错误处理                                                     |
| ResultError              | 1922 | `ResultError`                                                    | 终态错误与单 terminal 去重                                   |
| Hook types               | 1955 | `HookEvent` / `HookCallback`                                     | SDK hooks                                                    |
| Tool input/output types  | 2425 | `Bash` / `Read` / `Write` / `Grep`                               | 工具输入输出类型                                             |
| Continuous conversation  | 3154 | continuous conversation                                          | 长期 Client 示例                                             |
| Error handling           | 3235 | error handling / `ResultError`                                   | SDK 异常处理示例                                             |
| Sandbox                  | 3278 | `SandboxSettings`                                                | 沙箱配置                                                     |
| Permissions fallback     | 3394 | unsandboxed commands / `can_use_tool`                            | 非沙箱命令权限兜底                                           |

## 常用关键词定位

| 关键词                  | 首批匹配行号             |
| ----------------------- | ------------------------ |
| `query`                 | 21, 43, 48, 55, 76       |
| `ClaudeSDKClient`       | 21, 37, 432, 446, 485    |
| `ClaudeAgentOptions`    | 50, 56, 66, 747, 775     |
| `permission_mode`       | 78, 449, 657, 759, 807   |
| `can_use_tool`          | 655, 660, 780, 833, 1109 |
| `allowed_tools`         | 79, 172, 657, 755, 807   |
| `mcp`                   | 88, 98, 165, 178, 455    |
| `session`               | 27, 34, 45, 231, 279     |
| `hooks`                 | 32, 452, 657, 781, 1955  |
| `CLINotFoundError`      | 1882, 1899               |
| `ResultError`           | 1882, 1922, 3239         |
| `ProcessError`          | 1882, 1924, 1950         |
| `forward_subagent_text` | 785, 838                 |
| `parent_agent_id`       | 310                      |

## 推荐读取方式

示例：需要确认 permission callback：

```text
1. 读本索引。
2. 读 python-sdk-cheatsheet.md 的 permission 部分。
3. 读取 docs/action/API文档/python.md 1080-1205 附近。
```

示例：需要确认 message streaming：

```text
1. 读本索引。
2. 读 python-sdk-cheatsheet.md 的 message 部分。
3. 读取 docs/action/API文档/python.md 1461-1665 附近。
```
