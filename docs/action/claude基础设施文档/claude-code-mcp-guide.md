# Claude Code MCP Servers 完整指南

## 一、什么是 MCP

MCP（Model Context Protocol）= **Claude Code 与外部工具/服务的标准化连接协议**。通过 MCP Server，Claude 可以调用外部能力——浏览器自动化、文档搜索、数据库查询、API 调用等。

> MCP 是"USB 接口"——它定义了一个统一的插拔标准，让任何符合协议的工具都能被 Claude 即插即用。

| | MCP Server | Hook | Skill | Agent |
|---|---|---|---|---|
| 本质 | 外部工具连接器 | 事件响应器 | 知识包 | 执行者 |
| 运行位置 | 独立进程 / 远程服务 | 外部脚本 | Claude 上下文内 | 独立上下文 |
| 谁调用它 | Claude 通过工具调用 | 系统自动触发 | Claude 通过 Skill 工具 | Claude 通过 Agent 工具 |
| 提供什么 | 新的工具能力 | 自动化/审计 | 知识/指令 | 委托执行 |
| 配置位置 | `.mcp.json` / `~/.claude.json` | `settings.json` hooks 字段 | `.claude/skills/` | `.claude/agents/` |

**关键区别**：Hook 是 Claude "向外推"（事件驱动），MCP 是 Claude "向外拉"（主动调用外部工具）。

---

## 二、MCP 解决的问题

| 问题 | 无 MCP | 有 MCP |
|------|--------|--------|
| Claude 无法操作浏览器 | 只能让用户手动操作 | Playwright MCP 自动化 UI 测试 |
| 文档过时/幻觉 | 基于训练数据回答（可能过期） | Context7 实时拉取最新文档 |
| 无法看 Chrome 控制台 | 用户截图描述 bug | Claude in Chrome 直接读取 console |
| 无法查询外部仓库架构 | 用户手动复制 README | DeepWiki 一键获取仓库结构 |
| 每个工具都要写 Skill | 大量重复的 API 封装 | MCP 提供标准化工具接口 |
| 工具无法跨项目复用 | 每个项目重新配置 | `~/.claude.json` 全局 MCP 一次配置 |

---

## 三、核心概念详解

### 3.1 MCP 的通信模型

```
Claude Code (客户端)
     │
     │ 1. 发现工具列表（启动时）
     │ 2. 调用工具（运行时）
     │ 3. 接收结果
     │
     ▼
┌─────────────────────────────────┐
│  MCP Server（独立进程/远程服务）  │
│                                 │
│  暴露工具列表:                   │
│  - browser_snapshot             │
│  - browser_click                │
│  - browser_navigate             │
│  ...                            │
│                                 │
│  通信方式:                       │
│  - stdio（本地进程，JSON-RPC）   │
│  - http/sse（远程服务）          │
└─────────────────────────────────┘
```

### 3.2 两种传输类型

| 类型 | 机制 | 适用场景 | 示例 |
|------|------|----------|------|
| **stdio** | 本地生成子进程，通过 stdin/stdout 通信 | 本地工具、CLI 封装 | Playwright、Context7 |
| **http** | 连接远程 HTTP/SSE 端点 | 远程 API、团队共享服务 | 自建 MCP 网关 |

### 3.3 工具命名规范

MCP 工具在 Claude Code 中使用三段式命名：

```
mcp__<server-name>__<tool-name>

例如：
mcp__playwright__browser_snapshot     ← playwright 服务器的 browser_snapshot 工具
mcp__context7__resolve-library-id     ← context7 服务器的 resolve-library-id 工具
mcp__deepwiki__read_wiki_structure    ← deepwiki 服务器的 read_wiki_structure 工具
```

这个命名在权限规则中使用：

```json
{
  "permissions": {
    "allow": [
      "mcp__playwright__*",              // playwright 所有工具放行
      "mcp__context7__*",                // context7 所有工具放行
      "mcp__reddit-mcp-server__search_reddit"  // 单个工具精确放行
    ],
    "deny": [
      "mcp__dangerous-server__*"         // 整个服务器禁止
    ]
  }
}
```

### 3.4 MCP 与 Skill 的区别

两者都能给 Claude 新能力，但方式完全不同：

| | MCP Server | Skill |
|---|---|---|
| 提供的是 | 可执行的**工具**（Claude 调用，服务器执行） | 可读的**指令**（Claude 读后自己执行） |
| 谁执行操作 | MCP Server 进程 | Claude 自己 |
| 需要运行时依赖？ | 是（Node.js、Python 等） | 否（纯文本） |
| 能否离线工作？ | 不能（需要进程/网络） | 能（纯知识注入） |
| 典型例子 | Playwright 操控浏览器 | weather-fetcher 告诉 Claude 用哪个 URL |

**选择决策**：
- 操作需要外部进程执行（浏览器、数据库、API）→ MCP
- 操作 Claude 自己能完成（调用 API、生成文件）→ Skill

---

## 四、配置文件与作用域

### 4.1 三级 MCP 配置

| 作用域 | 位置 | 提交到 git？ | 适用场景 |
|--------|------|:------------:|----------|
| **项目级** | `<project>/.mcp.json` | ✓ 团队共享 | 项目开发必需的工具 |
| **用户级** | `~/.claude.json` 的 `mcpServers` 字段 | ✗ | 个人全局工具 |
| **代理级** | Agent frontmatter 的 `mcpServers` 字段 | ✓ | 特定代理专用工具 |

**优先级**：代理级 > 项目级 > 用户级

### 4.2 `.mcp.json` 文件结构

本仓库的 `.mcp.json`：

```json
{
  "mcpServers": {
    "playwright": {
      "command": "npx",
      "args": ["-y", "@playwright/mcp@0.0.70"]
    },
    "context7": {
      "command": "npx",
      "args": ["-y", "@upstash/context7-mcp@2.1.8"]
    },
    "deepwiki": {
      "command": "npx",
      "args": ["-y", "deepwiki-mcp@0.0.6"]
    }
  }
}
```

### 4.3 完整配置语法

```json
{
  "mcpServers": {
    // stdio 类型（本地进程）
    "server-name": {
      "command": "npx",                    // 启动命令
      "args": ["-y", "package-name"],      // 命令参数
      "env": {                             // 环境变量（可选）
        "API_KEY": "xxx"
      },
      "cwd": "/path/to/dir"               // 工作目录（可选）
    },

    // http 类型（远程服务）
    "remote-server": {
      "type": "http",
      "url": "https://mcp.example.com/mcp",
      "headers": {                         // 请求头（可选）
        "Authorization": "Bearer ${MCP_TOKEN}"
      }
    }
  }
}
```

### 4.4 环境变量展开

避免在 `.mcp.json` 中硬编码密钥：

```json
{
  "mcpServers": {
    "private-api": {
      "type": "http",
      "url": "https://api.example.com/mcp?token=${MY_API_TOKEN}"
    }
  }
}
```

`${MY_API_TOKEN}` 在运行时从环境变量中读取。可以配合 `settings.json` 的 `env` 字段注入：

```json
// .claude/settings.json
{
  "env": {
    "MY_API_TOKEN": "sk-xxx"
  }
}
```

或更安全的方式——放在 git-ignored 的 `.claude/settings.local.json` 中。

---

## 五、settings.json 中的 MCP 控制

| 字段 | 类型 | 作用 |
|------|------|------|
| `enableAllProjectMcpServers` | `boolean` | `true` = 自动启用 `.mcp.json` 中所有服务器，无需逐个确认 |
| `enabledMcpjsonServers` | `string[]` | 允许启用的服务器名称白名单 |
| `disabledMcpjsonServers` | `string[]` | 禁止启用的服务器名称黑名单 |

本仓库设置：

```json
{
  "enableAllProjectMcpServers": true,    // 自动启用所有
  "permissions": {
    "allow": [
      "mcp__ide__*",                     // IDE MCP 全部放行
      "mcp__chrome-devtools__*",         // Chrome DevTools 全部放行
      "mcp__claude-in-chrome__*",        // Claude in Chrome 全部放行
      "mcp__playwright__*",              // Playwright 全部放行
      "mcp__reddit-mcp-server__search_reddit",   // Reddit 仅搜索
      "mcp__reddit-mcp-server__get_post_details", // Reddit 仅详情
      "mcp__tavily-web-search__tavily_search",   // Tavily 仅搜索
      "mcp__tavily-web-search__tavily_extract"   // Tavily 仅提取
    ]
  }
}
```

**权限粒度**：
- `mcp__playwright__*` — 服务器所有工具放行
- `mcp__reddit-mcp-server__search_reddit` — 单个工具精确放行
- `mcp__*` — 所有 MCP 服务器所有工具放行（最宽松）

---

## 六、本仓库 MCP Server 详解

### Server 1：Playwright

```json
"playwright": {
  "command": "npx",
  "args": ["-y", "@playwright/mcp@0.0.70"]
}
```

| 属性 | 值 |
|------|-----|
| 来源 | Microsoft 官方 |
| 用途 | 浏览器自动化——UI 测试、截图、表单填写 |
| 特点 | 基于 Accessibility Tree（语义化定位），支持 Chromium/Firefox/WebKit |
| 典型工具 | `browser_navigate`、`browser_snapshot`、`browser_click`、`browser_type` |
| Token 开销 | ~13.7k tokens（6.8% 上下文） |

### Server 2：Context7

```json
"context7": {
  "command": "npx",
  "args": ["-y", "@upstash/context7-mcp@2.1.8"]
}
```

| 属性 | 值 |
|------|-----|
| 来源 | Upstash 开源 |
| 用途 | 实时获取最新库/框架文档，防止 Claude 使用过期 API |
| 特点 | 按需拉取文档片段，不占用整个文档的上下文 |
| 典型工具 | `resolve-library-id`、`get-library-docs` |
| 解决问题 | Claude 训练数据截止导致的 API 幻觉 |

### Server 3：DeepWiki

```json
"deepwiki": {
  "command": "npx",
  "args": ["-y", "deepwiki-mcp@0.0.6"]
}
```

| 属性 | 值 |
|------|-----|
| 来源 | 社区开源 |
| 用途 | 获取 GitHub 仓库的结构化 wiki 文档——架构、API、依赖关系 |
| 特点 | 将任意仓库转为可查询的结构化知识 |
| 典型工具 | `read_wiki_structure`、`read_wiki_contents` |
| 解决问题 | 快速理解陌生仓库而不需克隆 |

---

## 七、Agent 中的 MCP 配置

Agent frontmatter 支持 `mcpServers` 字段，为代理配置专属 MCP：

```yaml
---
name: database-agent
description: 数据库操作代理
mcpServers:
  - postgres-mcp              # 引用 .mcp.json 或 ~/.claude.json 中已有的服务器
  - name: inline-server       # 或内联定义
    command: npx
    args: ["-y", "some-mcp"]
---
```

**为什么要给 Agent 专属 MCP？**

| 场景 | 做法 |
|------|------|
| Agent 需要的工具主对话不需要 | 只在 Agent 中启用，减少主对话工具列表噪音 |
| 安全隔离 | 数据库 MCP 只给 database-agent，其他代理不能操作 |
| 成本控制 | MCP 工具描述占 token，只在需要时加载 |

---

## 八、MCP 工具的权限模型

```
┌────────────────────────────────────────────────────────────┐
│  .mcp.json 定义了哪些服务器可用（声明）                       │
│  settings.json enableAllProjectMcpServers 控制是否自动启用   │
│  settings.json permissions 控制哪些工具可免确认调用          │
└────────────────────────────────────────────────────────────┘

三层控制：
1. 服务器层：是否启用该 MCP Server
2. 工具层：该服务器的哪些工具可用
3. 权限层：调用时是否需要用户确认

层层收紧示例：
  ✅ MCP Server 已启用 (enableAllProjectMcpServers: true)
  ✅ 工具存在 (playwright 暴露了 browser_navigate)
  ❓ 权限检查:
     - "mcp__playwright__*" 在 allow 中 → 自动放行
     - 不在 allow 中 → 弹窗确认
     - 在 deny 中 → 禁止调用
```

---

## 九、MCP 与 Hooks 的协作

MCP 和 Hooks 可以配合使用：

### Hooks 可监控 MCP 调用

```json
{
  "hooks": {
    "PreToolUse": [{
      "matcher": "mcp__.*",           // 匹配所有 MCP 工具
      "hooks": [{
        "type": "command",
        "command": "./scripts/audit-mcp-calls.sh"
      }]
    }]
  }
}
```

### Hooks 中的 Elicitation 事件

当 MCP Server 需要用户输入时，触发 `Elicitation` / `ElicitationResult` hook：

```json
{
  "hooks": {
    "Elicitation": [{
      "matcher": "my-mcp-server",     // 按 MCP 服务器名匹配
      "hooks": [{
        "type": "command",
        "command": "./scripts/auto-answer-mcp.sh"
      }]
    }]
  }
}
```

---

## 十、浏览器自动化 MCP 对比

本仓库涉及三种浏览器 MCP，选型参考：

| 维度 | Playwright MCP | Chrome DevTools MCP | Claude in Chrome |
|------|---------------|--------------------|--------------------|
| 来源 | Microsoft 官方 | Google Chrome 团队 | Anthropic 官方 |
| Token 开销 | 13.7k (6.8%) | 19.0k (9.5%) | 15.4k (7.7%) |
| 浏览器支持 | Chromium + Firefox + WebKit | 仅 Chrome | 仅 Chrome |
| 定位方式 | Accessibility Tree（语义化） | CSS/XPath | 视觉 + DOM |
| CI/CD | ✅ 支持 Headless | ✅ 支持 | ❌ 需要桌面 |
| 调试能力 | 基础 | ✅ 强（Network/Performance） | ✅ 强（Console） |
| 适合 | UI 测试、E2E、跨浏览器 | 性能分析、网络调试 | 真实浏览器交互、调试 |

**选择建议**：
- 自动化测试 → **Playwright**
- 性能调优/网络分析 → **Chrome DevTools**
- 调试用户可见的真实问题 → **Claude in Chrome**

---

## 十一、MCP 在整体架构中的位置

```
┌─────────────────────────────────────────────────────────────────┐
│                       外部世界                                    │
│  ┌───────┐ ┌───────┐ ┌───────┐ ┌───────┐ ┌───────┐           │
│  │Browser│ │  Docs │ │  DB   │ │GitHub │ │Remote │           │
│  │       │ │Library│ │       │ │ Wiki  │ │  API  │           │
│  └───┬───┘ └───┬───┘ └───┬───┘ └───┬───┘ └───┬───┘           │
│      │         │         │         │         │                 │
│      ▼         ▼         ▼         ▼         ▼                 │
│  ┌─────────────────────────────────────────────────┐           │
│  │          MCP Servers（桥梁层）                     │           │
│  │  playwright │ context7 │ deepwiki │ custom...    │           │
│  └─────────────────────────┬───────────────────────┘           │
└────────────────────────────┼───────────────────────────────────┘
                             │ 工具调用（mcp__server__tool）
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                   Claude Code 内部                               │
├─────────────────────────────────────────────────────────────────┤
│  上下文注入层：CLAUDE.md │ Rules │ Skills                        │
├─────────────────────────────────────────────────────────────────┤
│  执行链路：Command → Agent → Skill                               │
├─────────────────────────────────────────────────────────────────┤
│  生命周期层：Hooks (监控 MCP 调用、审计、自动化)                   │
├─────────────────────────────────────────────────────────────────┤
│  权限层：settings.json permissions (控制 MCP 工具访问)            │
└─────────────────────────────────────────────────────────────────┘
```

MCP 是 Claude Code 向上连接外部世界的**工具层**：
- 向上：连接浏览器、文档库、数据库、API
- 向下：被 Claude 的主循环/Agent/Command 通过工具调用使用
- 横向：被 Hooks 监控、被 permissions 管控

---

## 十二、MCP 设计最佳实践

| 实践 | 原因 |
|------|------|
| 精选 3-5 个高频 MCP，不贪多 | "15 个 MCP 只用 4 个"——每个 MCP 的工具描述都占 token |
| 密钥用 `${ENV_VAR}` 展开 | 避免 API key 提交到 git |
| `enableAllProjectMcpServers: true` 用于团队统一 | 免去每个成员首次确认的麻烦 |
| 权限按工具粒度放行 | `mcp__reddit__search_reddit` 比 `mcp__reddit__*` 更安全 |
| 浏览器 MCP 按场景选型 | 测试用 Playwright，调试用 Chrome DevTools |
| Agent 专属 MCP 做安全隔离 | 数据库/支付等敏感 MCP 不要全局暴露 |
| 版本锁定（如 `@0.0.70`） | 防止自动升级引入 breaking change |
| stdio 类型加 `-y` 参数 | npx 自动确认安装，避免交互式提示阻塞 |

---

## 十三、常见 MCP Server 推荐

| 服务器 | 用途 | 推荐度 |
|--------|------|:------:|
| [**Playwright**](https://github.com/microsoft/playwright-mcp) | 浏览器自动化、UI 测试 | ⭐⭐⭐ |
| [**Context7**](https://github.com/upstash/context7) | 实时文档获取，防 API 幻觉 | ⭐⭐⭐ |
| [**Claude in Chrome**](https://github.com/nicobailon/claude-code-in-chrome-mcp) | 真实浏览器调试 | ⭐⭐⭐ |
| [**DeepWiki**](https://github.com/devanshusemwal/deepwiki-mcp) | GitHub 仓库结构化文档 | ⭐⭐ |
| [**Excalidraw**](https://github.com/antonpk1/excalidraw-mcp-app) | 架构图/流程图生成 | ⭐⭐ |
| [**Chrome DevTools**](https://developer.chrome.com/blog/chrome-devtools-mcp) | 性能分析、网络调试 | ⭐⭐ |

推荐组合策略：

```
研究（Context7/DeepWiki）→ 开发 → 调试（Playwright/Chrome）→ 文档（Excalidraw）
```

---

## 十四、MCP 与 Skill 的选型决策树

```
这个外部能力...
│
├─ 需要独立进程执行？（浏览器操控、数据库查询）
│   └─→ MCP Server
│
├─ Claude 自己能通过 WebFetch/Bash 完成？
│   └─→ Skill（提供指令，让 Claude 自己做）
│
├─ 需要跨项目复用？
│   ├─ 是 → MCP（~/.claude.json 全局配置）
│   └─ 否 → Skill（项目内 .claude/skills/）
│
├─ 需要实时交互/状态保持？（浏览器会话、DB 连接）
│   └─→ MCP Server（进程保持运行，管理状态）
│
└─ 只需要一次性知识/步骤？
    └─→ Skill（纯文本，零运行时依赖）
```
