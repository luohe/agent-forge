# Claude Code LSP Servers 完整指南

## 一、什么是 LSP Server

LSP（Language Server Protocol）Server = **语言级代码理解引擎**。它是一个独立运行的语言分析进程，通过标准化协议为 Claude Code 提供 IDE 级的代码智能能力——类型检查、跳转定义、查找引用、重命名重构等。

> LSP 是"给 Claude 装上 IDE 的眼睛"——让它从"grep 文本搜索"升级到"语义级代码理解"。

| | LSP Server | MCP Server | Skill | Agent |
|---|---|---|---|---|
| 本质 | 语言分析进程 | 外部工具连接器 | 知识包 | 执行者 |
| 提供的能力 | 代码理解（定义、引用、诊断） | 工具调用（浏览器、API） | 知识/指令 | 委托执行 |
| 交互模式 | 被动响应查询 | 主动执行操作 | 被动注入 | 主动执行 |
| 常驻？ | 是（维护项目索引） | 是/按需 | 否 | 按需启动 |
| 配置方式 | Plugin 独有 | `.mcp.json` / Plugin | `.claude/skills/` / Plugin | `.claude/agents/` / Plugin |
| 协议标准 | LSP（微软，2016 年发布） | MCP（Anthropic，2024 年发布） | 无协议（纯文本） | 无协议 |

**关键区别**：MCP 是"给 Claude 新的手（做事能力）"，LSP 是"给 Claude 更好的眼睛（理解能力）"。

---

## 二、LSP 解决的问题

| 问题 | 无 LSP 的 Claude | 有 LSP 的 Claude |
|------|-------------------|-------------------|
| 找函数定义 | `grep -rn "function xxx"` → 可能匹配注释/字符串 | `go-to-definition` → 精确跳转，跨文件 |
| 找所有引用 | `grep "xxx"` → 大量误匹配 | `find-references` → 只返回真正引用 |
| 类型错误 | 等编译/运行时才发现 | 实时诊断（未保存即报错） |
| 重命名变量 | 全局替换（可能改错同名不同义的） | 语义重命名（只改真正引用） |
| 理解类型 | 读 .d.ts 或推断 | hover 获取完整类型信息 |
| 补全建议 | 基于训练数据猜测 | 基于当前项目实际类型系统 |
| 大规模重构 | grep + 手动验证（漏改风险高） | LSP 精确定位所有受影响点 |

### 具体案例

```
场景：重命名接口 UserProfile → AccountProfile（跨 50 个文件使用）

无 LSP：
  grep -rn "UserProfile" → 命中 87 处
  其中包括：注释中的 "// deprecated UserProfile"
            字符串 "error: UserProfile not found"
            类型别名 type OldUserProfile = ...
  → 需要人工逐个判断是否该改

有 LSP：
  find-references(UserProfile) → 精确返回 50 个类型引用
  不包含注释、字符串、别名中的文本匹配
  → Claude 直接安全重命名
```

---

## 三、核心概念详解

### 3.1 LSP 协议简史

LSP 是微软在 2016 年为 VS Code 设计的协议，解决"每个 IDE 都要为每种语言重写分析器"的 M×N 问题：

```
之前（M×N）：
  IDE A ──── 语言 1 分析器
  IDE A ──── 语言 2 分析器
  IDE B ──── 语言 1 分析器
  IDE B ──── 语言 2 分析器

之后（M+N）：
  IDE A ─┐
  IDE B ─┤── LSP 协议 ──┬── Language Server 1
  IDE C ─┘              ├── Language Server 2
  Claude Code ─────────┘└── Language Server 3
```

Claude Code 作为"又一个客户端"接入了已有的 LSP 生态——无需重新造轮子，直接复用 VS Code 用的同一套语言服务器。

### 3.2 LSP 的通信模型

```
Claude Code（LSP 客户端）
     │
     │  stdio（JSON-RPC 2.0）
     │
     ▼
┌─────────────────────────────────────┐
│  Language Server（独立进程）          │
│                                     │
│  启动时：                            │
│  ├─ 扫描项目文件                     │
│  ├─ 构建 AST / 类型索引             │
│  └─ 进入就绪状态                     │
│                                     │
│  响应请求：                           │
│  ├─ textDocument/definition         │
│  ├─ textDocument/references         │
│  ├─ textDocument/diagnostic         │
│  ├─ textDocument/hover              │
│  ├─ textDocument/rename             │
│  └─ textDocument/completion         │
└─────────────────────────────────────┘
```

### 3.3 LSP 提供的核心能力

| LSP 方法 | 能力 | Claude 如何使用 |
|----------|------|----------------|
| `textDocument/definition` | 跳转定义 | 精确定位函数/类/变量的声明位置 |
| `textDocument/references` | 查找引用 | 重构前知道谁在用这个符号 |
| `textDocument/diagnostic` | 诊断错误 | 编辑后立即知道是否引入类型错误 |
| `textDocument/hover` | 悬停信息 | 获取变量/函数的完整类型签名 |
| `textDocument/rename` | 语义重命名 | 跨文件安全重命名，不误改 |
| `textDocument/completion` | 补全建议 | 基于真实类型系统的建议（非训练数据） |
| `textDocument/signatureHelp` | 签名帮助 | 函数调用时知道参数类型和顺序 |

### 3.4 extensionToLanguage 映射

每个 LSP Plugin 声明自己处理哪些文件扩展名：

```json
"extensionToLanguage": {
  ".ts": "typescript",
  ".tsx": "typescriptreact",
  ".js": "javascript",
  ".jsx": "javascriptreact",
  ".mts": "typescript",
  ".cts": "typescript"
}
```

Claude Code 读取或编辑匹配扩展名的文件时，自动将请求路由到对应的 LSP Server。

### 3.5 LSP vs grep/Glob/Grep 工具

| 维度 | grep/Glob/Grep | LSP |
|------|----------------|-----|
| 搜索方式 | 文本模式匹配 | 语法树 + 类型系统 |
| 精确度 | 可能误匹配（注释、字符串） | 只匹配语义引用 |
| 跨文件 | 需要指定搜索范围 | 自动覆盖整个项目 |
| 类型信息 | 无 | 完整类型推导 |
| 速度（首次） | 快（无需索引） | 慢（需要启动 + 建索引） |
| 速度（后续） | 每次全扫 | 增量更新，几乎即时 |
| 依赖 | 无 | 需要安装语言服务器 |

**两者不是替代关系，而是互补**：grep 适合快速文本搜索，LSP 适合语义级操作。

---

## 四、配置结构

### Plugin 中的 lspServers 字段

```json
{
  "name": "typescript-lsp",
  "version": "1.0.0",
  "description": "TypeScript/JavaScript language server for enhanced code intelligence",
  "lspServers": {
    "typescript": {                          // 服务器标识符
      "command": "typescript-language-server", // 启动命令
      "args": ["--stdio"],                   // 启动参数
      "extensionToLanguage": {               // 文件扩展名 → 语言 ID 映射
        ".ts": "typescript",
        ".tsx": "typescriptreact",
        ".js": "javascript",
        ".jsx": "javascriptreact",
        ".mts": "typescript",
        ".cts": "typescript",
        ".mjs": "javascript",
        ".cjs": "javascript"
      },
      "startupTimeout": 120000               // 可选：启动超时（毫秒）
    }
  }
}
```

### 字段详解

| 字段 | 类型 | 必填 | 作用 |
|------|------|:----:|------|
| **command** | `string` | 是 | 语言服务器的可执行文件名 |
| **args** | `string[]` | 否 | 启动参数（通常 `["--stdio"]`） |
| **extensionToLanguage** | `Record<string, string>` | 是 | 文件扩展名到 LSP language ID 的映射 |
| **startupTimeout** | `number` | 否 | 启动超时毫秒数（默认合理值，Java/Kotlin 需要更长：120000） |

---

## 五、全部 12 个官方 LSP Plugin

| Plugin 名 | Language Server | 语言 | 安装命令 | 文件扩展名 |
|-----------|----------------|------|----------|-----------|
| **typescript-lsp** | `typescript-language-server` | TypeScript / JavaScript | `npm i -g typescript-language-server typescript` | `.ts` `.tsx` `.js` `.jsx` `.mts` `.cts` `.mjs` `.cjs` |
| **pyright-lsp** | `pyright-langserver` | Python | `npm i -g pyright` 或 `pip install pyright` | `.py` `.pyi` |
| **rust-analyzer-lsp** | `rust-analyzer` | Rust | `rustup component add rust-analyzer` | `.rs` |
| **gopls-lsp** | `gopls` | Go | `go install golang.org/x/tools/gopls@latest` | `.go` |
| **swift-lsp** | `sourcekit-lsp` | Swift | Xcode 自带 | `.swift` |
| **ruby-lsp** | `ruby-lsp` | Ruby | `gem install ruby-lsp` | `.rb` `.rake` `.gemspec` `.ru` `.erb` |
| **clangd-lsp** | `clangd` | C / C++ | 平台包管理器安装 | `.c` `.h` `.cpp` `.cc` `.cxx` `.hpp` `.hxx` |
| **kotlin-lsp** | `kotlin-lsp` | Kotlin | Kotlin 官方发布 | `.kt` `.kts` |
| **jdtls-lsp** | `jdtls` | Java | Eclipse JDT.LS 发布 | `.java` |
| **lua-lsp** | `lua-language-server` | Lua | `brew install lua-language-server` | `.lua` |
| **php-lsp** | `intelephense` | PHP | `npm i -g intelephense` | `.php` |
| **csharp-lsp** | `csharp-ls` | C# | `dotnet tool install -g csharp-ls` | `.cs` |

---

## 六、安装与使用

### 安装流程

```bash
# Step 1: 安装 Claude Code LSP Plugin
claude plugins install typescript-lsp

# Step 2: 安装语言服务器本身（Plugin 不包含服务器二进制）
npm install -g typescript-language-server typescript

# Step 3: 重启 Claude Code 会话
# → LSP 自动启动，Claude 获得 TypeScript 语义分析能力
```

**注意**：Plugin 只是配置文件（告诉 Claude Code 怎么启动 LSP），语言服务器二进制本身需要单独安装到系统 PATH 中。

### 验证是否生效

安装后 Claude Code 编辑 `.ts` 文件时，会自动使用 LSP 获取精确的类型信息和引用关系——你会注意到：
- 重命名更精确（不误改字符串中的同名文本）
- 错误发现更快（无需运行 tsc 也能报类型错误）
- 跳转定义不再依赖 grep

### 多语言项目

可以同时安装多个 LSP Plugin：

```bash
claude plugins install typescript-lsp
claude plugins install pyright-lsp
claude plugins install rust-analyzer-lsp
```

Claude Code 根据文件扩展名自动路由到对应 LSP——编辑 `.ts` 用 TypeScript Server，编辑 `.py` 用 Pyright，互不干扰。

---

## 七、LSP 的启动与生命周期

```
Claude Code 会话启动
     │
     ├─ 检查已安装的 LSP Plugin
     │
     ├─ 对每个 LSP Plugin：
     │     ├─ 检查 command 是否在 PATH 中
     │     ├─ 启动 Language Server 进程
     │     ├─ 发送 initialize 请求
     │     ├─ 等待就绪（startupTimeout 内）
     │     └─ 注册 extensionToLanguage 映射
     │
     ├─ 会话进行中...
     │     ├─ Claude 读取/编辑 .ts 文件
     │     │     └─ 自动查询 TypeScript LSP
     │     ├─ Claude 读取/编辑 .py 文件
     │     │     └─ 自动查询 Pyright LSP
     │     └─ Claude 读取 .md 文件
     │           └─ 无 LSP 匹配，正常文本处理
     │
     └─ 会话结束
           └─ 关闭所有 LSP Server 进程
```

### 启动时间考虑

| 语言 | 典型启动时间 | 原因 |
|------|:------------:|------|
| TypeScript | 2-5 秒 | 需要解析 tsconfig + node_modules 类型 |
| Python (Pyright) | 1-3 秒 | 轻量级静态分析 |
| Rust | 10-30 秒 | cargo 构建 + 宏展开 |
| Java (jdtls) | 30-120 秒 | JVM 启动 + 项目索引 |
| Go | 2-5 秒 | 轻量 |
| C/C++ (clangd) | 5-15 秒 | 需要 compile_commands.json |

Java 和 Kotlin 的 `startupTimeout: 120000`（120 秒）就是为了给 JVM 足够的启动时间。

---

## 八、LSP 与其他模块的关系

### LSP + Skill 的协作

```
场景：Claude 使用 "frontend-conventions" Skill 重构组件

无 LSP：
  Skill 说"重命名 Button → PrimaryButton"
  → Claude 用 grep 找到 45 处 "Button"
  → 误改了 CSS class ".button-group" 和注释中的 "Button component"

有 LSP：
  Skill 说"重命名 Button → PrimaryButton"
  → Claude 通过 LSP find-references 找到 38 处真正的类型引用
  → 精确重命名，零误改
```

### LSP + Agent 的协作

```
场景：code-review Agent 检查 PR 中的类型问题

无 LSP：
  Agent 只能读代码文本，看不出隐含的类型错误

有 LSP：
  Agent 请求 LSP diagnostics
  → 发现 3 处类型不匹配（参数类型变了但调用方没更新）
  → 报告精确的类型错误及位置
```

### 在整体架构中的位置

```
┌─────────────────────────────────────────────────────────────┐
│  代码理解层（LSP）                                            │
│  ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐              │
│  │TS LSP  │ │Pyright │ │  gopls │ │rust-   │              │
│  │        │ │        │ │        │ │analyzer│  ...          │
│  └───┬────┘ └───┬────┘ └───┬────┘ └───┬────┘              │
│      └──────────┴──────────┴──────────┘                    │
│                     │                                       │
│                     │ 语义级查询（定义、引用、诊断）            │
│                     ▼                                       │
├─────────────────────────────────────────────────────────────┤
│  Claude Code 主循环                                          │
│  ├─ 读文件时：查询 LSP 获取类型/诊断                          │
│  ├─ 编辑时：通过 LSP 验证修改不引入错误                       │
│  └─ 重构时：通过 LSP 精确定位所有引用                         │
├─────────────────────────────────────────────────────────────┤
│  文本处理层（grep/Glob/Read）                                │
│  └─ 当无 LSP 时的退化方案                                    │
└─────────────────────────────────────────────────────────────┘
```

---

## 九、LSP vs MCP 深度对比

| 维度 | LSP Server | MCP Server |
|------|-----------|-----------|
| 协议来源 | 微软（2016，为 VS Code 设计） | Anthropic（2024，为 AI Agent 设计） |
| 核心目的 | 代码理解 + 导航 | 工具调用 + 外部集成 |
| 通信方向 | Claude 查询 → Server 响应 | Claude 调用 → Server 执行 |
| 状态模型 | 有状态（维护项目索引） | 通常无状态 / 轻状态 |
| 副作用 | 无（只读分析） | 有（可修改外部系统） |
| 文件关联 | 通过 extensionToLanguage 自动关联 | 通过 permission 规则手动关联 |
| Claude 视角 | "帮我理解这段代码" | "帮我做这件事" |
| 配置方式 | 仅 Plugin 提供 | `.mcp.json` + Plugin |
| 典型例子 | TypeScript Server 告诉 Claude 某变量的类型 | Playwright 替 Claude 点击按钮 |
| Token 开销 | 极低（查询结果简短精确） | 中等（工具描述 + 响应） |
| 安全风险 | 极低（只读） | 中等（可执行操作） |

---

## 十、何时需要 / 不需要 LSP

### 需要 LSP 的场景

| 场景 | 为什么需要 |
|------|-----------|
| 大规模重构 | 精确找到所有引用，避免误改 |
| 类型安全的修改 | 改完立刻知道是否引入类型错误 |
| 理解陌生代码库 | 跳转定义比 grep 快 10x |
| 接口变更影响分析 | 知道谁在用这个接口 |
| 跨文件依赖追踪 | 类型系统级别的依赖图 |

### 不需要 LSP 的场景

| 场景 | 为什么不需要 |
|------|-------------|
| 小项目（< 20 文件） | grep 够用，启动 LSP 反而是开销 |
| 文本搜索 / 日志分析 | LSP 不处理非代码文件 |
| 单文件修改 | 不涉及跨文件引用 |
| 动态语言弱类型代码 | LSP 在动态代码上分析能力有限 |
| 脚本 / 配置文件 | .json/.yaml/.md 没有对应 LSP |

---

## 十一、LSP 设计最佳实践

| 实践 | 原因 |
|------|------|
| 只安装项目主语言的 LSP | 每个 LSP 是独立进程，占用内存和启动时间 |
| 确保语言服务器在 PATH 中 | Plugin 不打包二进制，需要全局安装 |
| Java/Kotlin 项目留足 startupTimeout | JVM 启动慢，默认超时可能不够 |
| C/C++ 项目准备 compile_commands.json | clangd 需要编译数据库才能正确分析 |
| monorepo 注意项目根 | LSP 从 Claude Code 工作目录开始索引 |
| 不需要时不装 | LSP 是优化而非必需——Claude 无 LSP 也能工作 |

---

## 十二、安装速查表

### 按语言选择

```bash
# TypeScript / JavaScript
claude plugins install typescript-lsp
npm install -g typescript-language-server typescript

# Python
claude plugins install pyright-lsp
pip install pyright  # 或 npm install -g pyright

# Rust
claude plugins install rust-analyzer-lsp
rustup component add rust-analyzer

# Go
claude plugins install gopls-lsp
go install golang.org/x/tools/gopls@latest

# Swift (macOS)
claude plugins install swift-lsp
# sourcekit-lsp 随 Xcode 自带

# Ruby
claude plugins install ruby-lsp
gem install ruby-lsp

# C/C++
claude plugins install clangd-lsp
# brew install llvm (macOS) 或 apt install clangd (Linux)

# Java
claude plugins install jdtls-lsp
# 从 Eclipse JDT.LS 发布页下载

# Kotlin
claude plugins install kotlin-lsp
# 从 Kotlin 官方发布下载

# PHP
claude plugins install php-lsp
npm install -g intelephense

# Lua
claude plugins install lua-lsp
brew install lua-language-server  # macOS

# C#
claude plugins install csharp-lsp
dotnet tool install -g csharp-ls
```

---

## 十三、LSP 在 Plugin 生态中的独特地位

```
Plugin 可包含的组件：
┌─────────────────────────────────────────────────┐
│  Skills     ← 本地 .claude/skills/ 也能做       │
│  Agents     ← 本地 .claude/agents/ 也能做       │
│  Hooks      ← 本地 settings.json 也能做         │
│  MCP        ← 本地 .mcp.json 也能做             │
│  ─────────────────────────────────────────────  │
│  LSP        ← ⚡ 只有 Plugin 能提供              │
└─────────────────────────────────────────────────┘
```

LSP 是 Plugin 系统引入的**唯一全新能力类型**——其他组件（Skills/Agents/Hooks/MCP）都可以通过本地 `.claude/` 配置实现。这使得 LSP 成为安装 Plugin 最有说服力的理由之一。
