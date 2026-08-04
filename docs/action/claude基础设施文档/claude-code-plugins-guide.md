# Claude Code Plugins 完整指南

## 一、什么是 Plugin

Plugin（插件）= **可分发的 Claude Code 扩展包**。它将 Skills、Agents、Hooks、MCP Servers、LSP Servers 打包成一个可安装、可更新、可分享的单元，通过 Marketplace 分发。

> Plugin 是"App Store 的 App"——你不需要手动复制 `.claude/skills/` 文件，只需 `claude plugins install` 一条命令就能获得一整套配置好的能力。

| | Plugin | Skill（本地） | Agent（本地） | MCP Server |
|---|--------|--------------|--------------|------------|
| 本质 | 分发包（含多种组件） | 单个知识单元 | 单个执行者 | 单个工具连接器 |
| 安装方式 | `claude plugins install` | 手动创建 `.claude/skills/` | 手动创建 `.claude/agents/` | 手动配置 `.mcp.json` |
| 可包含 | Skills + Agents + Hooks + MCP + LSP | 仅 SKILL.md + 附属文件 | 仅 agent .md | 仅服务器配置 |
| 可更新 | `claude plugins update` | 手动修改 | 手动修改 | 手动修改 |
| 可分享 | Marketplace 分发 | 复制文件 | 复制文件 | 复制配置 |
| 来源 | 官方/社区 Marketplace | 自己编写 | 自己编写 | npm/自建 |

**核心理解**：Plugin 不是新概念——它是已有模块（Skills/Agents/Hooks/MCP/LSP）的**打包与分发机制**。

---

## 二、Plugin 解决的问题

| 问题 | 无 Plugin | 有 Plugin |
|------|-----------|-----------|
| 复用他人的最佳实践 | 手动复制 .claude/ 文件 | 一条命令安装 |
| 版本管理 | 无版本概念，难以追踪变更 | 语义化版本 + `update` 命令 |
| 团队统一配置 | 每人手动配置 | 项目级安装，提交到 git |
| 社区共享 | GitHub 仓库 + 手动整合 | Marketplace 浏览 + 即装即用 |
| 组件依赖 | Skills + Hooks + MCP 分散配置 | 一个 plugin 统一管理 |
| Token 成本透明 | 不知道加载了多少上下文 | `details` 命令显示 token 开销 |

---

## 三、核心概念详解

### 3.1 Plugin 的组成结构

一个 Plugin 可包含以下任意组合的组件：

```
plugin-name/
├── .claude-plugin/
│   └── plugin.json         ← 清单文件（必需）
├── skills/                 ← 0-N 个 Skills
│   ├── engineering/
│   │   ├── tdd/
│   │   │   └── SKILL.md
│   │   ├── code-review/
│   │   │   └── SKILL.md
│   │   └── ...
│   └── productivity/
│       ├── grilling/
│       │   └── SKILL.md
│       └── ...
├── agents/                 ← 0-N 个 Agents
│   └── *.md
├── hooks/                  ← 0-N 个 Hooks
│   └── scripts/
├── mcp-servers/            ← 0-N 个 MCP Servers
└── lsp-servers/            ← 0-N 个 LSP Servers
```

### 3.2 plugin.json 清单文件

```json
{
  "name": "mattpocock-skills",
  "version": "1.2.0",
  "description": "Matt Pocock's agent skills for real engineering...",
  "author": {
    "name": "Matt Pocock",
    "url": "https://www.aihero.dev"
  },
  "homepage": "https://www.aihero.dev/s/skills-newsletter",
  "repository": "https://github.com/mattpocock/skills",
  "license": "MIT",
  "keywords": ["engineering", "skills", "tdd", "code-review"],
  "skills": [
    "./skills/engineering/tdd",
    "./skills/engineering/code-review",
    "./skills/productivity/grilling",
    ...
  ]
}
```

| 字段 | 类型 | 必填 | 作用 |
|------|------|:----:|------|
| **name** | `string` | 是 | 插件标识符（安装/更新/卸载时使用） |
| **version** | `string` | 是 | 语义化版本号 |
| **description** | `string` | 是 | 一行描述 |
| **author** | `object` | 否 | 作者信息（name, email, url） |
| **homepage** | `string` | 否 | 主页 URL |
| **repository** | `string` | 否 | 源码仓库 URL |
| **license** | `string` | 否 | 开源协议 |
| **keywords** | `string[]` | 否 | 搜索关键词 |
| **skills** | `string[]` | 否 | Skill 目录路径列表 |
| **agents** | `string[]` | 否 | Agent 文件路径列表 |
| **hooks** | `object` | 否 | Hook 配置 |
| **mcpServers** | `object` | 否 | MCP Server 配置 |
| **lspServers** | `object` | 否 | LSP Server 配置 |

### 3.3 Marketplace（市场）

Marketplace 是 Plugin 的分发源——类似 npm registry 或 apt repository。

```
┌────────────────────────────────────────────────────┐
│  Marketplace: claude-plugins-official (Anthropic)   │
│                                                    │
│  内置插件 (plugins/)：                              │
│  ├── code-review                                   │
│  ├── explanatory-output-style                      │
│  ├── hookify                                       │
│  ├── plugin-dev                                    │
│  ├── ralph-loop                                    │
│  ├── typescript-lsp                                │
│  └── ... (39 个)                                   │
│                                                    │
│  外部插件 (external_plugins/)：                     │
│  ├── context7                                      │
│  ├── playwright                                    │
│  ├── linear                                        │
│  ├── asana                                         │
│  ├── github                                        │
│  ├── gitlab                                        │
│  └── ... (15 个)                                   │
└────────────────────────────────────────────────────┘
```

### 3.4 安装作用域

| 作用域 | 标志 | 存储位置 | 效果 |
|--------|------|----------|------|
| **user** | `--scope user`（默认） | `~/.claude/plugins/` | 所有项目可用 |
| **project** | `--scope project` | `<project>/.claude/plugins/` | 团队共享，提交到 git |
| **local** | `--scope local` | `<project>/.claude/plugins.local/` | 个人项目级，git-ignored |

---

## 四、CLI 命令完整参考

### 安装与卸载

```bash
# 安装插件（默认 user 作用域）
claude plugins install mattpocock-skills

# 指定 marketplace 安装
claude plugins install mattpocock-skills@claude-plugins-official

# 指定作用域
claude plugins install mattpocock-skills --scope project

# 安装时设置配置
claude plugins install my-plugin --config api_key=xxx --config region=us

# 卸载
claude plugins uninstall mattpocock-skills

# 更新
claude plugins update mattpocock-skills

# 自动清理不再需要的依赖
claude plugins prune
```

### 查看与管理

```bash
# 列出已安装插件
claude plugins list

# 查看插件详情（组件清单 + Token 开销）
claude plugins details mattpocock-skills

# 启用/禁用
claude plugins enable mattpocock-skills
claude plugins disable mattpocock-skills
claude plugins disable --all    # 禁用全部
```

### Marketplace 管理

```bash
# 列出已配置的 marketplace
claude plugins marketplace list

# 添加 marketplace（GitHub 仓库）
claude plugins marketplace add https://github.com/my-org/my-marketplace

# 添加本地 marketplace
claude plugins marketplace add /path/to/local/marketplace

# 更新 marketplace 索引
claude plugins marketplace update

# 移除 marketplace
claude plugins marketplace remove my-marketplace
```

### 创建插件

```bash
# 脚手架新插件
claude plugins init my-plugin

# 指定包含的组件
claude plugins init my-plugin --with skills agents hooks mcp

# 验证插件结构
claude plugins validate ./path/to/plugin

# 创建发布 tag
claude plugins tag ./path/to/plugin
```

---

## 五、Plugin 的加载机制

```
Claude Code 启动
     │
     ├─ 扫描已安装 plugins（user + project + local）
     │     │
     │     ├─ 读取每个 plugin 的 plugin.json
     │     ├─ 注册 skills → 出现在 /skill-name 菜单和自动发现中
     │     ├─ 注册 agents → 出现在 Agent 路由表中
     │     ├─ 注册 hooks → 加入事件监听
     │     ├─ 启动 MCP servers → 可用工具列表扩展
     │     └─ 启动 LSP servers → 语言分析能力
     │
     └─ 会话开始...
         │
         ├─ always-on token 开销：~1,030 tok（skill descriptions 注入）
         ├─ on-invoke 开销：调用某个 skill 时额外 ~200-3k tok
         └─ Claude 可通过 description 自动发现并调用 plugin skills
```

### Token 开销模型

Plugin 的 token 开销分两层：

| 层级 | 时机 | 内容 | 示例（mattpocock-skills） |
|------|------|------|---------------------------|
| **always-on** | 每次会话启动 | 所有 skill 的 name + description | ~1,030 tok（22 个 skills） |
| **on-invoke** | 调用某个 skill 时 | 该 skill 的完整 SKILL.md 内容 | ~160 到 ~2.9k tok 不等 |

查看具体开销：`claude plugins details <name>`

---

## 六、实际示例：mattpocock-skills

当前系统已安装的 Plugin：

```
❯ mattpocock-skills@claude-plugins-official
  Version: 1.2.0
  Scope: user
  Status: ✔ enabled
```

### 组件清单

| 组件类型 | 数量 | 内容 |
|----------|:----:|------|
| Skills | 22 | tdd, code-review, grilling, domain-modeling, research, prototype... |
| Agents | 0 | — |
| Hooks | 0 | — |
| MCP Servers | 0 | — |
| LSP Servers | 0 | — |

### Skill 分类

| 类别 | Skills |
|------|--------|
| 工程实践 | `tdd`, `code-review`, `diagnosing-bugs`, `codebase-design`, `domain-modeling`, `implement`, `prototype`, `research`, `resolving-merge-conflicts`, `to-spec`, `to-tickets`, `triage`, `wayfinder`, `improve-codebase-architecture` |
| 生产力 | `grilling`, `grill-me`, `grill-with-docs`, `handoff`, `teach`, `writing-great-skills` |
| 通用 | `ask-matt`, `setup-matt-pocock-skills` |

### 调用方式

安装后，Plugin 的 Skills 与本地 Skills 使用方式完全一致：

```
# 用户直接调用（/菜单中可见）
/mattpocock-skills:tdd
/mattpocock-skills:grilling
/mattpocock-skills:code-review

# Claude 自动发现（根据 description 匹配）
用户："帮我做测试驱动开发" → Claude 自动调用 tdd skill
用户："grill 一下这个方案" → Claude 自动调用 grilling skill
```

### Plugin Skill 命名规则

```
<plugin-name>:<skill-name>

例如：
mattpocock-skills:tdd
mattpocock-skills:code-review
mattpocock-skills:diagnosing-bugs
```

本地 Skill 无前缀，Plugin Skill 带 `plugin-name:` 前缀——避免命名冲突。

---

## 七、官方 Marketplace 中的插件

### 内置插件（Anthropic 维护，39 个）

| 类别 | 插件示例 |
|------|----------|
| 代码质量 | `code-review`, `code-simplifier`, `code-modernization`, `security-guidance` |
| 开发流程 | `feature-dev`, `commit-commands`, `pr-review-toolkit`, `session-report` |
| 语言 LSP | `typescript-lsp`, `pyright-lsp`, `rust-analyzer-lsp`, `gopls-lsp`, `swift-lsp`, `ruby-lsp`, `clangd-lsp`, `kotlin-lsp`, `lua-lsp`, `php-lsp`, `csharp-lsp`, `jdtls-lsp` |
| 输出风格 | `explanatory-output-style`, `learning-output-style` |
| 插件开发 | `plugin-dev`, `skill-creator`, `example-plugin` |
| 工具集成 | `hookify`, `mcp-server-dev`, `mcp-tunnels` |
| 高级模式 | `ralph-loop`（自演化循环）, `playground` |
| 专业领域 | `math-olympiad`, `frontend-design`, `agent-sdk-dev` |

### 外部插件（第三方维护，15 个）

| 插件 | 集成目标 |
|------|----------|
| `context7` | Upstash 实时文档 |
| `playwright` | Microsoft 浏览器自动化 |
| `linear` | Linear 项目管理 |
| `asana` | Asana 任务管理 |
| `github` | GitHub API 深度集成 |
| `gitlab` | GitLab 集成 |
| `firebase` | Firebase 管理 |
| `terraform` | Terraform IaC |
| `discord` | Discord bot |
| `telegram` | Telegram bot |
| `imessage` | iMessage 集成 |
| `greptile` | 代码搜索 |
| `serena` | 语义代码导航 |
| `laravel-boost` | Laravel 开发 |
| `fakechat` | 模拟对话测试 |

---

## 八、创建自己的 Plugin

### 脚手架

```bash
claude plugins init my-awesome-plugin --with skills agents hooks
```

生成结构：

```
~/.claude/skills/my-awesome-plugin/
├── .claude-plugin/
│   └── plugin.json           ← 编辑此清单
├── skills/
│   └── my-skill/
│       └── SKILL.md          ← 编写 Skill
├── agents/
│   └── my-agent.md           ← 编写 Agent
└── hooks/
    └── scripts/
        └── my-hook.sh        ← 编写 Hook
```

### plugin.json 最小配置

```json
{
  "name": "my-awesome-plugin",
  "version": "0.1.0",
  "description": "我的自定义插件",
  "author": { "name": "Your Name" },
  "skills": [
    "./skills/my-skill"
  ]
}
```

### 发布到 Marketplace

1. 创建 Git 仓库
2. `claude plugins validate .` 验证结构
3. `claude plugins tag .` 创建版本 tag
4. 提交到 Marketplace 仓库（PR 到 Anthropic 官方或自建 marketplace）

### 自建团队 Marketplace

```bash
# 添加团队私有 marketplace
claude plugins marketplace add https://github.com/my-company/claude-plugins

# 团队成员安装
claude plugins install company-conventions@my-company-marketplace
```

---

## 九、Plugin vs 本地配置的选型

```
你要做的是...
│
├─ 团队内部统一配置？
│   ├─ 不需要版本管理 → 本地 .claude/ 提交到 git
│   └─ 需要版本管理 + 多项目复用 → Plugin (project scope)
│
├─ 分享给社区？
│   └─→ Plugin + Marketplace
│
├─ 个人使用多个项目？
│   ├─ 简单单个 skill → ~/.claude/skills/ 直接创建
│   └─ 复杂组合（skills + hooks + mcp）→ Plugin (user scope)
│
├─ 安装他人的最佳实践？
│   └─→ claude plugins install xxx
│
└─ 仅当前项目使用，不想分发？
    └─→ 本地 .claude/ 目录，不需要 plugin 机制
```

---

## 十、Plugin 在整体架构中的位置

```
┌─────────────────────────────────────────────────────────────────────┐
│                    分发与安装层（Plugin 机制）                         │
│  ┌─────────────────────────────────────────────────────────────┐    │
│  │  Marketplace → install → 解包到本地                          │    │
│  │                                                             │    │
│  │  Plugin 可包含 ↓ 所有已有模块的组合                           │    │
│  └─────────────────────────────────────────────────────────────┘    │
├─────────────────────────────────────────────────────────────────────┤
│                    上下文注入层                                       │
│  CLAUDE.md │ Rules │ Skills（本地 + Plugin 提供）                    │
├─────────────────────────────────────────────────────────────────────┤
│                    执行链路                                           │
│  Command → Agent（本地 + Plugin 提供）→ Skill                        │
├─────────────────────────────────────────────────────────────────────┤
│                    工具层                                             │
│  MCP Servers（.mcp.json + Plugin 提供）│ LSP Servers（Plugin 提供）  │
├─────────────────────────────────────────────────────────────────────┤
│                    生命周期层                                         │
│  Hooks（settings.json + Plugin 提供）                                │
└─────────────────────────────────────────────────────────────────────┘
```

Plugin 是**分发层**——它不引入新的概念，而是把已有模块打包成可安装单元。安装后，Plugin 的组件就像本地创建的一样工作。

---

## 十一、Plugin 设计最佳实践

| 实践 | 原因 |
|------|------|
| 只打包相关组件 | `mattpocock-skills` 只有 Skills，没有 Hooks/MCP——保持职责单一 |
| 关注 always-on token 开销 | 22 个 skills 的 description 总共 ~1,030 tok 是合理的；50 个就太多了 |
| 用 `details` 命令检查 token 成本 | 安装前评估对上下文窗口的影响 |
| Skill description 写清楚触发条件 | Claude 通过 description 自动发现——模糊描述 = 误触发 |
| 版本锁定依赖 | Plugin 如果依赖 MCP Server，固定版本号 |
| user scope 用于个人工具 | 不影响团队成员 |
| project scope 用于团队统一 | 配合 `settings.json` 提交到 git |
| 发布前 `validate` | 确保 plugin.json 结构正确 |

---

## 十二、Plugin 环境变量

Plugin 的 hook 脚本和 MCP Server 可使用特殊环境变量：

| 变量 | 含义 |
|------|------|
| `${CLAUDE_PLUGIN_ROOT}` | Plugin 的安装根目录 |
| `${CLAUDE_PLUGIN_DATA}` | Plugin 的持久数据目录（更新后保留） |
| `${CLAUDE_PROJECT_DIR}` | 当前项目根目录 |

---

## 十三、与其他模块的关系总结

| 模块 | 本地方式 | Plugin 方式 | 区别 |
|------|----------|-------------|------|
| Skill | `.claude/skills/xxx/SKILL.md` | Plugin 安装后自动注册 | 命名：本地无前缀，plugin 带 `plugin:skill` 前缀 |
| Agent | `.claude/agents/xxx.md` | Plugin 安装后自动注册 | 相同行为 |
| Hook | `settings.json` hooks 字段 | Plugin 安装时自动配置 | Plugin hooks 带 `[Plugin]` 标记 |
| MCP | `.mcp.json` | Plugin 安装时自动启动 | Plugin MCP 由 plugin 生命周期管理 |
| LSP | 无本地等价物 | Plugin 独有能力 | 提供语言分析（补全、诊断、跳转） |

**LSP 是 Plugin 独有的能力**——本地 `.claude/` 配置无法直接集成 Language Server，只有通过 Plugin 才能获得语言级代码分析。
