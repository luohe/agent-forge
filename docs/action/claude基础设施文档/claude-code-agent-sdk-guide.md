# Claude Code Agent SDK 完整指南

## 一、什么是 Agent SDK

Agent SDK = **Claude Code 的编程接口（npm 包）**。它让你用 TypeScript/JavaScript 代码构建自定义 AI Agent 应用——不是在终端对话，而是在你的程序中嵌入 Claude Code 的全部能力（工具调用、文件操作、MCP、子代理、Session 管理等）。

> Agent SDK 是"把 Claude Code 从终端搬进你的代码"——CLI 是人用的交互界面，SDK 是程序用的 API 接口。

| | Agent SDK | Claude CLI (Claude Code) | Anthropic Messages API |
|---|---|---|---|
| 本质 | 编程接口（npm 包） | 交互式终端工具 | 底层 HTTP API |
| 使用者 | 开发者的代码 | 开发者本人 | 开发者的代码 |
| 内置工具 | ✓（Bash/Read/Edit/Write...） | ✓ | ✗（需自己实现） |
| MCP 支持 | ✓ | ✓ | ✗ |
| 子代理 | ✓ | ✓ | ✗ |
| Session 管理 | ✓ | ✓ | ✗（需自己管理） |
| 文件操作 | ✓（直接操作文件系统） | ✓ | ✗ |
| 系统 Prompt | 最小化（需手动配置） | 完整模块化（自动加载） | 完全自定义 |
| 适合 | 构建 AI 应用/服务 | 日常开发 | 底层定制 |

**核心理解**：Agent SDK 不是"另一种调 API 的方式"——它包含了一个**完整的 Claude Code 运行时**（内置二进制），所以能用 Bash、读写文件、调 MCP，而普通 Messages API 做不到这些。

---

## 二、Agent SDK 解决的问题

| 问题 | 用 Messages API | 用 Agent SDK |
|------|-----------------|--------------|
| 需要文件操作能力 | 自己实现 Read/Write/Edit 工具 | 内置 18+ 工具（一行代码搞定） |
| 需要执行命令 | 自己实现 Bash 沙箱 + 安全过滤 | 内置 Bash 工具 + 权限系统 |
| 需要多轮 Agent 循环 | 自己写 while loop + tool_use 处理 | `query()` 自动循环直到完成 |
| 需要子代理 | 自己管理多进程/多上下文 | `agents` 选项直接定义 |
| 需要权限控制 | 自己实现 allow/deny 逻辑 | `permissionMode` + `canUseTool` |
| 需要 MCP 工具 | 自己实现 MCP 客户端 | `mcpServers` 选项自动连接 |
| 需要 Session 持久化 | 自己存储对话历史 | 自动持久化 + resume |
| 需要沙箱执行 | 自己配 Docker | `sandbox` 选项 |

---

## 三、安装与基本使用

### 安装

```bash
npm install @anthropic-ai/claude-agent-sdk
```

SDK 自动附带对应平台的 Claude Code 二进制（如 `@anthropic-ai/claude-agent-sdk-darwin-arm64`），无需单独安装 Claude Code CLI。

### 最简示例

```typescript
import { query } from "@anthropic-ai/claude-agent-sdk";

for await (const message of query({ prompt: "What files are here?" })) {
  if (message.type === "assistant") {
    console.log(message.message.content);
  }
}
```

这一段代码做了什么：
1. 启动一个 Claude Code 子进程
2. 发送 prompt
3. Claude 自动使用 Bash(`ls`) 和 Read 工具查看文件
4. 流式返回每条消息
5. 自动结束

---

## 四、核心 API

### 4.1 `query()` — 主函数

```typescript
import { query } from "@anthropic-ai/claude-agent-sdk";

const conversation = query({
  prompt: "Fix the bug in src/auth.ts",
  options: {
    model: "sonnet",
    maxTurns: 10,
    permissionMode: "bypassPermissions",
    cwd: "/path/to/project",
    allowedTools: ["Edit(*)", "Read", "Bash(npm test)"],
  }
});

for await (const message of conversation) {
  // 处理每条消息
}
```

返回 `AsyncGenerator<SDKMessage>` —— 流式产出消息，直到 Claude 完成。

### 4.2 `startup()` — 预热（减少首次延迟）

```typescript
import { startup } from "@anthropic-ai/claude-agent-sdk";

// 应用启动时预热
const warm = await startup({ options: { maxTurns: 3 } });

// 后续 query 立即执行（无需等进程启动）
for await (const message of warm.query("What files are here?")) {
  console.log(message);
}
```

适合服务端应用——预热避免每次请求都付进程启动成本。

### 4.3 `tool()` — 自定义 MCP 工具

```typescript
import { tool, createSdkMcpServer, query } from "@anthropic-ai/claude-agent-sdk";
import { z } from "zod";

// 定义工具
const searchTool = tool(
  "search_database",
  "Search the product database",
  { query: z.string(), limit: z.number().optional() },
  async ({ query, limit }) => {
    const results = await db.search(query, limit ?? 10);
    return { content: [{ type: "text", text: JSON.stringify(results) }] };
  }
);

// 创建 MCP Server
const myServer = createSdkMcpServer({
  name: "my-tools",
  tools: [searchTool],
});

// 在 query 中使用
for await (const msg of query({
  prompt: "Find all products related to shoes",
  options: { mcpServers: { "my-tools": myServer } }
})) {
  // Claude 会自动调用 search_database 工具
}
```

### 4.4 Session 管理

```typescript
import { listSessions, getSessionMessages, renameSession } from "@anthropic-ai/claude-agent-sdk";

// 列出历史会话
const sessions = await listSessions({ dir: "/path/to/project", limit: 10 });

// 读取会话消息
const messages = await getSessionMessages(sessions[0].sessionId);

// 恢复会话
for await (const msg of query({
  prompt: "Continue where we left off",
  options: { resume: sessions[0].sessionId }
})) { ... }
```

---

## 五、Options 核心配置（重点字段）

| 字段 | 类型 | 作用 |
|------|------|------|
| **prompt** | `string` | 输入 prompt |
| **model** | `string` | 模型（`sonnet`/`opus`/`haiku` 或完整 ID） |
| **maxTurns** | `number` | 最大工具调用轮次 |
| **maxBudgetUsd** | `number` | 成本上限（USD） |
| **permissionMode** | `string` | 权限模式（同 CLI） |
| **allowedTools** | `string[]` | 工具白名单 |
| **disallowedTools** | `string[]` | 工具黑名单 |
| **cwd** | `string` | 工作目录 |
| **mcpServers** | `Record<string, config>` | MCP 服务器 |
| **agents** | `Record<string, def>` | 自定义子代理 |
| **tools** | `string[]` | 可用工具列表 |
| **skills** | `string[] \| 'all'` | 可用 Skills |
| **hooks** | `Record<event, handler[]>` | 生命周期 Hooks |
| **systemPrompt** | `string \| preset` | 系统 Prompt |
| **settings** | `string \| Settings` | Settings 配置 |
| **env** | `Record<string, string>` | 环境变量 |
| **effort** | `string` | 推理努力级别 |
| **resume** | `string` | 恢复指定会话 |
| **continue** | `boolean` | 继续最近会话 |
| **sandbox** | `SandboxSettings` | 沙箱配置 |
| **outputFormat** | `{ type, schema }` | 结构化输出 |
| **canUseTool** | `function` | 自定义权限判断 |
| **enableFileCheckpointing** | `boolean` | 文件回退追踪 |
| **persistSession** | `boolean` | 是否持久化会话 |
| **sessionStore** | `SessionStore` | 外部存储适配 |
| **forwardSubagentText** | `boolean` | 转发子代理文本 |
| **plugins** | `SdkPluginConfig[]` | 加载 Plugins |

---

## 六、SDK vs CLI 的系统 Prompt 差异

| | CLI（Claude Code 终端） | SDK（默认） |
|---|---|---|
| 系统 Prompt 大小 | ~269 基础 + 条件加载（完整） | 最小化 |
| 内置安全规则 | ✓（完整注入防御） | 最小化 |
| CLAUDE.md 自动加载 | ✓ | ✗（需 `systemPrompt: { type: 'preset', preset: 'claude_code' }`） |
| 编码指导 | ✓（格式、安全、风格） | ✗ |
| 环境上下文 | ✓（git status, OS, CWD） | ✗ |

### 复用 CLI 完整 Prompt

```typescript
query({
  prompt: "...",
  options: {
    systemPrompt: {
      type: "preset",
      preset: "claude_code",   // 使用 CLI 的完整系统 prompt
      append: "额外指令..."     // 追加自定义指令
    }
  }
})
```

---

## 七、权限控制

### permissionMode

与 CLI 相同的 5 种模式：

```typescript
query({
  prompt: "...",
  options: {
    permissionMode: "bypassPermissions",            // 跳过所有（沙箱用）
    allowDangerouslySkipPermissions: true,           // 必须配合设置
  }
})
```

### canUseTool（自定义权限回调）

```typescript
query({
  prompt: "...",
  options: {
    canUseTool: async (toolName, input) => {
      if (toolName === "Bash" && input.command.includes("rm")) {
        return { behavior: "deny", message: "不允许删除文件" };
      }
      return { behavior: "allow" };
    }
  }
})
```

当权限流程走到"需要用户确认"时，调用此回调——程序化替代"弹窗确认"。

---

## 八、子代理（Subagents）

```typescript
query({
  prompt: "Review this PR",
  options: {
    agents: {
      "security-reviewer": {
        description: "Reviews code for security issues",
        prompt: "You are a security expert...",
        model: "opus",
        allowedTools: ["Read", "Grep", "Glob"],
      },
      "perf-reviewer": {
        description: "Reviews code for performance",
        prompt: "You are a performance expert...",
      }
    }
  }
})
```

Claude 在执行中可以调用这些自定义代理——与 CLI 的 `.claude/agents/` 文件等价，但用代码动态定义。

---

## 九、MCP Server 集成

```typescript
query({
  prompt: "Check the database",
  options: {
    mcpServers: {
      // stdio 类型（本地进程）
      "playwright": {
        command: "npx",
        args: ["-y", "@playwright/mcp"],
      },
      // 内联 SDK MCP Server（同进程）
      "my-tools": createSdkMcpServer({
        name: "my-tools",
        tools: [searchTool, writeTool],
      }),
      // HTTP 类型（远程）
      "remote-api": {
        type: "http",
        url: "https://mcp.example.com/mcp",
      }
    }
  }
})
```

三种 MCP 接入方式：
1. **stdio**（启动外部进程）—— 与 `.mcp.json` 相同
2. **SDK inline**（`createSdkMcpServer`）—— 同进程，零网络开销
3. **HTTP**（远程服务）—— 连接远程 MCP 端点

---

## 十、结构化输出

```typescript
const conversation = query({
  prompt: "Analyze the codebase and list all API endpoints",
  options: {
    outputFormat: {
      type: "json_schema",
      schema: {
        type: "object",
        properties: {
          endpoints: {
            type: "array",
            items: {
              type: "object",
              properties: {
                method: { type: "string" },
                path: { type: "string" },
                handler: { type: "string" },
              },
              required: ["method", "path", "handler"]
            }
          }
        },
        required: ["endpoints"]
      }
    }
  }
});

// 最终消息包含符合 schema 的 JSON
```

---

## 十一、Query 对象方法（运行时控制）

`query()` 返回的对象不仅是消息流，还提供运行时控制能力：

| 方法 | 作用 |
|------|------|
| `interrupt()` | 打断当前执行 |
| `rewindFiles(messageId)` | 回退文件到指定消息时的状态 |
| `setPermissionMode(mode)` | 运行时切换权限模式 |
| `setModel(model)` | 运行时切换模型 |
| `applyFlagSettings(settings)` | 运行时修改 settings |
| `streamInput(stream)` | 流式输入新消息（多轮对话） |
| `stopTask(taskId)` | 停止后台任务 |
| `close()` | 强制关闭 |
| `mcpServerStatus()` | 查看 MCP 服务器状态 |
| `setMcpServers(servers)` | 动态更换 MCP |

---

## 十二、消息类型

SDK 流式输出的消息类型：

| 类型 | 含义 |
|------|------|
| `system` | 系统初始化消息（capabilities） |
| `assistant` | Claude 的回复（文本/工具调用） |
| `user` | 用户消息（工具结果等） |
| `result` | 最终结果（包含 cost、session_id） |
| `task_progress` | 子代理进度更新 |
| `hook_started` / `hook_response` | Hook 生命周期事件 |
| `prompt_suggestion` | 建议的下一步 prompt |

---

## 十三、典型应用场景

### 场景 1：自动化 Code Review 服务

```typescript
import { query } from "@anthropic-ai/claude-agent-sdk";

async function reviewPR(diff: string) {
  const messages = [];
  for await (const msg of query({
    prompt: `Review this diff for bugs and security issues:\n${diff}`,
    options: {
      model: "opus",
      maxTurns: 5,
      permissionMode: "plan",  // 只读，不修改
      outputFormat: { type: "json_schema", schema: REVIEW_SCHEMA }
    }
  })) {
    if (msg.type === "result") return msg.result;
  }
}
```

### 场景 2：CI/CD 自动修复

```typescript
for await (const msg of query({
  prompt: "Fix the failing tests and commit",
  options: {
    cwd: "/workspace",
    permissionMode: "bypassPermissions",
    allowDangerouslySkipPermissions: true,
    maxTurns: 20,
    maxBudgetUsd: 5.00,
  }
})) { ... }
```

### 场景 3：带自定义工具的聊天应用

```typescript
const dbTool = tool("query_db", "Run SQL query", { sql: z.string() },
  async ({ sql }) => {
    const result = await pool.query(sql);
    return { content: [{ type: "text", text: JSON.stringify(result.rows) }] };
  }
);

const server = createSdkMcpServer({ name: "app-tools", tools: [dbTool] });

for await (const msg of query({
  prompt: userMessage,
  options: { mcpServers: { "app-tools": server }, resume: sessionId }
})) { ... }
```

### 场景 4：多轮流式对话

```typescript
const conversation = query({
  prompt: asyncIterableOfUserMessages,  // AsyncIterable<SDKUserMessage>
  options: { ... }
});

// 用户每次输入通过 streamInput 发送
await conversation.streamInput(newUserMessage);
```

---

## 十四、SDK vs CLI 的选型

```
你的需求是...
│
├─ 日常开发，人在终端交互？
│   └─→ CLI（claude 命令）
│
├─ 构建 AI 产品/服务/API？
│   └─→ Agent SDK
│
├─ CI/CD 自动化（一次性任务）？
│   ├─ 简单场景 → CLI -p mode（claude -p "..."）
│   └─ 复杂场景 → Agent SDK（更细粒度控制）
│
├─ 需要自定义工具（数据库/内部API）？
│   └─→ Agent SDK（createSdkMcpServer）
│
├─ 需要嵌入到 Web 应用？
│   └─→ Agent SDK（服务端运行，API 暴露给前端）
│
└─ 只需要调 Claude API 做文本生成/分类？
    └─→ Anthropic Messages API（不需要 Agent SDK 的文件/工具能力）
```

---

## 十五、Agent SDK 在整体架构中的位置

```
┌──────────────────────────────────────────────────────────────┐
│  你的应用代码                                                  │
│                                                              │
│  import { query, tool, createSdkMcpServer }                  │
│  from "@anthropic-ai/claude-agent-sdk"                       │
│                                                              │
│  query({ prompt, options }) → AsyncGenerator<Message>        │
└────────────────────────────┬─────────────────────────────────┘
                             │ 启动子进程
                             ▼
┌──────────────────────────────────────────────────────────────┐
│  Claude Code 运行时（bundled binary）                          │
│  ┌────────────────────────────────────────────────────────┐  │
│  │  与 CLI 相同的完整能力：                                  │  │
│  │  Tools: Bash, Read, Write, Edit, Glob, Grep, Agent...   │  │
│  │  MCP: stdio / http / inline SDK server                  │  │
│  │  Subagents: agents 选项定义                              │  │
│  │  Permissions: permissionMode + canUseTool               │  │
│  │  Hooks: hooks 选项注册                                   │  │
│  │  Skills: skills 选项加载                                  │  │
│  │  Session: 自动持久化 + resume                            │  │
│  └────────────────────────────────────────────────────────┘  │
└────────────────────────────┬─────────────────────────────────┘
                             │ API 调用
                             ▼
┌──────────────────────────────────────────────────────────────┐
│  Anthropic API / Bedrock / Vertex                            │
└──────────────────────────────────────────────────────────────┘
```

SDK 是"CLI 的可编程外壳"——它启动一个完整的 Claude Code 运行时作为子进程，通过 JSON-RPC 通信，暴露流式 API 给你的应用代码。

---

## 十六、Agent SDK 最佳实践

| 实践 | 原因 |
|------|------|
| 生产环境用 `startup()` 预热 | 避免每次请求付 2-5s 进程启动成本 |
| 用 `createSdkMcpServer` 而非 stdio MCP | 同进程通信，零网络开销 |
| 设 `maxTurns` + `maxBudgetUsd` | 防止失控消耗 |
| 用 `canUseTool` 而非 `bypassPermissions` | 程序化权限控制比全放行安全 |
| `systemPrompt: { preset: 'claude_code' }` 复用 CLI prompt | 获得完整安全规则 + 编码指导 |
| `outputFormat` 做结构化输出 | 比解析自由文本可靠 |
| `permissionMode: 'plan'` 用于只读场景 | 防止 SDK Agent 意外修改文件 |
| `env: { ...process.env, YOUR_VAR }` 传环境变量 | SDK 默认替换而非合并 env |
| 用 `sessionStore` 做外部持久化 | 支持跨机器 resume |
| `forwardSubagentText: true` 用于调试 | 看到子代理的完整思考过程 |

---

## 十七、限制与注意事项

| 限制 | 说明 |
|------|------|
| **仅 TypeScript/JavaScript** | 目前只有 TS/JS SDK（Python SDK 规划中） |
| **需要 Node.js 18+** | 运行时依赖 |
| **附带平台二进制** | npm 包含 ~100MB 的 Claude Code binary |
| **每次 query 一个子进程** | 不是无状态 API 调用，有进程管理开销 |
| **默认系统 prompt 最小化** | 需要显式配置才能获得 CLI 的完整能力 |
| **SDK 版本绑定 CLI 版本** | SDK v0.3.191 = Claude Code v2.1.191 |
| **不同于 Messages API** | 不能直接传 messages 数组，走的是 Agent 循环 |
