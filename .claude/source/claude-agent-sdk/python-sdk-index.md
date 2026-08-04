# Claude Agent SDK Python 文档索引

本索引用于避免每次 Agent SDK 任务完整读取大文档。

源文档：

```text
docs/action/API文档/python.md
```

源文档规模：约 3736 行。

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
| query 函数               |   62 | `query(`                                                         | 设计单次任务调用入口                                         |
| tool decorator           |  107 | `tool()`                                                         | 定义 SDK MCP/custom tool                                     |
| create_sdk_mcp_server    |  192 | `create_sdk_mcp_server`                                          | 进程内 MCP server                                            |
| sessions API             |  245 | `list_sessions` / `get_session_messages`                         | session 列表、消息、信息、标签                               |
| ClaudeSDKClient          |  445 | `ClaudeSDKClient`                                                | 连续会话、interrupt、MCP status、permission mode             |
| ClaudeAgentOptions       |  769 | `ClaudeAgentOptions`                                             | options、tools、mcp、permission、cwd、env、skills、sandbox   |
| settings sources         |  943 | `SettingSource`                                                  | settings 加载和 CI 一致性                                    |
| AgentDefinition          | 1116 | `AgentDefinition`                                                | programmatic subagents                                       |
| PermissionMode           | 1158 | `PermissionMode`                                                 | default、acceptEdits、plan、dontAsk、bypassPermissions、auto |
| CanUseTool               | 1187 | `CanUseTool`                                                     | SDK permission callback                                      |
| PermissionResult         | 1239 | `PermissionResult`                                               | allow/deny callback return                                   |
| MCP server config        | 1414 | `McpServerConfig`                                                | stdio/SSE/HTTP/SDK MCP 配置                                  |
| Message types            | 1539 | `Message` / `UserMessage` / `AssistantMessage` / `ResultMessage` | streaming/event mapping                                      |
| StreamEvent              | 1695 | `StreamEvent`                                                    | partial streaming                                            |
| Task messages            | 1767 | `TaskStartedMessage` / `TaskProgressMessage`                     | background task events                                       |
| Content blocks           | 1856 | `TextBlock` / `ToolUseBlock` / `ToolResultBlock`                 | assistant content parsing                                    |
| Error types              | 1911 | `CLINotFoundError` / `ProcessError`                              | 错误处理                                                     |
| Hook types               | 1978 | `HookEvent` / `HookCallback`                                     | SDK hooks                                                    |
| Tool input/output types  | 2454 | `Bash` / `Read` / `Write` / `Grep`                               | 工具输入输出类型                                             |
| Advanced client features | 3167 | continuous conversation / hooks / progress                       | 高级 client 模式                                             |
| Basic examples           | 3373 | Basic file operations / error handling / streaming               | 示例                                                         |
| Custom tools example     | 3455 | custom tools                                                     | 自定义工具                                                   |
| Sandbox                  | 3527 | `SandboxSettings`                                                | 沙箱配置                                                     |
| Permissions fallback     | 3643 | unsandboxed commands / `can_use_tool`                            | 非沙箱命令权限兜底                                           |

## 常用关键词定位

| 关键词               | 首批匹配行号                              |
| -------------------- | ----------------------------------------- |
| `query`              | 21, 27, 39, 62, 64, 67, 91, 100           |
| `ClaudeSDKClient`    | 21, 27, 48, 445, 459, 503, 507, 522       |
| `ClaudeAgentOptions` | 64, 70, 80, 91, 95, 214, 219, 239         |
| `permission_mode`    | 97, 466, 487, 611, 781, 826, 830, 852     |
| `can_use_tool`       | 682, 683, 802, 826, 852, 1231, 3645, 3672 |
| `allowed_tools`      | 241, 611, 682, 777, 787, 826, 836, 852    |
| `mcp`                | 109, 117, 127, 151, 167, 192, 194, 197    |
| `session`            | 29, 56, 64, 245, 247, 250, 255, 262       |
| `hooks`              | 34, 456, 803, 853, 1205, 1980, 2002, 2016 |
| `CLINotFoundError`   | 1924, 1929, 3405, 3412                    |
| `ProcessError`       | 1949, 1954, 3405, 3416                    |

## 推荐读取方式

示例：需要确认 permission callback：

```text
1. 读本索引。
2. 读 python-sdk-cheatsheet.md 的 permission 部分。
3. 读取 docs/action/API文档/python.md 1158-1280 附近。
```

示例：需要确认 message streaming：

```text
1. 读本索引。
2. 读 python-sdk-cheatsheet.md 的 message 部分。
3. 读取 docs/action/API文档/python.md 1539-1715 附近。
```
