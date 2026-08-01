# Dify CLI（difyctl）功能梳理

## 概述

`cli/` 目录是 Dify 平台的命令行客户端工具 **difyctl**，让用户通过终端完成认证登录、应用管理、运行调用、工作空间管理等全部操作。支持人类交互和 AI Agent 自动化调用两种模式。

---

## 架构分层

```
┌───────────────────────────────────────────────────┐
│  Commands 命令层（auth / get / run / describe …）  │  ← 面向用户的 CLI 交互
├───────────────────────────────────────────────────┤
│  Framework 框架层（解析、路由、输出格式化）          │  ← CLI 引擎
├───────────────────────────────────────────────────┤
│  API 层（app-run / app-meta / oauth-device …）    │  ← Dify 后端 API 客户端
├───────────────────────────────────────────────────┤
│  HTTP 层（client / retry / sse / proxy）           │  ← 网络传输
├───────────────────────────────────────────────────┤
│  Store 层（token / config / cache）                │  ← 本地持久化
└───────────────────────────────────────────────────┘
```

---

## 命令清单

### 认证命令（auth）

| 命令 | 功能 |
|------|------|
| `auth login` | OAuth Device Flow 浏览器登录 |
| `auth logout` | 登出并清除凭据 |
| `auth whoami` | 显示当前登录身份 |
| `auth list` | 列出所有已登录的账户 |
| `auth devices list` | 列出已授权设备 |
| `auth devices revoke` | 撤销设备授权 |

### 应用命令（app）

| 命令 | 功能 |
|------|------|
| `get app` | 列出工作空间内的应用 |
| `describe app <id>` | 查看应用详情（参数、模式、输入字段） |
| `run app <id> "message"` | 运行应用（支持 blocking / streaming） |
| `resume app <id>` | 恢复 HITL 暂停的应用执行 |
| `export studio-app` | 导出应用 DSL |
| `import studio-app` | 导入应用 DSL |

### 工作空间命令（workspace）

| 命令 | 功能 |
|------|------|
| `get workspace` | 列出可访问的工作空间 |
| `use workspace` | 切换当前活跃工作空间 |

### 成员管理（member）

| 命令 | 功能 |
|------|------|
| `get member` | 列出工作空间成员 |
| `create member` | 邀请新成员 |
| `set member` | 修改成员角色 |
| `delete member` | 移除成员 |

### 配置命令（config）

| 命令 | 功能 |
|------|------|
| `config view` | 查看当前配置 |
| `config get <key>` | 获取配置项 |
| `config set <key> <value>` | 设置配置项 |
| `config unset <key>` | 删除配置项 |
| `config path` | 显示配置文件路径 |

### 上下文切换（use）

| 命令 | 功能 |
|------|------|
| `use host` | 切换 Dify 实例地址 |
| `use account` | 切换当前账户 |
| `use workspace` | 切换工作空间 |

### 其他

| 命令 | 功能 |
|------|------|
| `env list` | 列出所有支持的环境变量 |
| `version` | 显示版本信息 |
| `skills install` | 为 AI Agent 安装 SKILL.md |

---

## 核心模块详解

### 1. Framework — CLI 框架（`src/framework/`）

自研轻量 CLI 框架，不依赖 Commander/Yargs：

| 文件 | 职责 |
|------|------|
| `command.ts` | Command 基类，定义 args/flags/effect/run |
| `flags.ts` | 参数解析（位置参数 + 命名 flag） |
| `registry.ts` | 命令注册与路由分发 |
| `output.ts` | 多格式输出引擎（table/json/yaml/name/text/wide） |
| `run.ts` | 命令执行入口 |
| `help.ts` | 帮助信息生成 |
| `stream.ts` | 流式输出支持 |

### 2. HTTP 层（`src/http/`）

| 文件 | 职责 |
|------|------|
| `client.ts` | 核心 HTTP 客户端（基于 fetch） |
| `retry.ts` | 幂等方法自动重试 + 指数退避（GET/PUT/DELETE） |
| `rate-limit.ts` | 429 限流处理 |
| `sse.ts` / `sse-dify.ts` | SSE 流解析（通用 + Dify 特化） |
| `proxy.ts` | HTTP/HTTPS 代理支持 |
| `error-mapper.ts` | HTTP 错误 → 语义化异常 |
| `orpc.ts` | oRPC 协议支持 |

### 3. Store — 本地持久化（`src/store/`）

| 文件 | 职责 |
|------|------|
| `token-store.ts` | 凭据存储（OS Keychain 优先，文件降级） |
| `store.ts` | YAML 文件读写（配置持久化） |
| `config-writer.ts` | 配置写入与原子更新 |
| `manager.ts` | Store 生命周期管理 |

### 4. Auth — 认证（`src/auth/`）

| 文件 | 职责 |
|------|------|
| `hosts.ts` | 多实例上下文管理（host + account + workspace） |

认证流程：OAuth 2.0 Device Flow
1. CLI 向 Dify 请求 device_code
2. 用户在浏览器中打开验证 URL 并输入 code
3. CLI 轮询授权状态（支持 slow_down / expired / denied）
4. 成功后 token 存入 OS Keychain

### 5. API 客户端（`src/api/`）

| 文件 | 职责 |
|------|------|
| `app-run.ts` | 应用执行（blocking + streaming） |
| `app-meta.ts` | 应用元信息获取（带缓存） |
| `app-reader.ts` | 应用列表读取 |
| `app-dsl.ts` | DSL 导入/导出 |
| `apps.ts` | 应用 CRUD |
| `account.ts` | 账户信息 |
| `members.ts` | 成员管理 |
| `workspaces.ts` | 工作空间管理 |
| `file-upload.ts` | 文件上传 |
| `oauth-device.ts` | OAuth Device Flow |
| `meta.ts` | 平台元信息 |

### 6. Run App — 执行引擎（`src/commands/run/app/`）

应用执行的核心模块，采用策略模式：

| 策略 | 场景 |
|------|------|
| `streaming-text.ts` | 流式 + 人类文本输出（逐字打印） |
| `streaming-structured.ts` | 流式 + 结构化输出（JSON/YAML 聚合 SSE） |

特性：
- **HITL（Human-in-the-Loop）**：Agent 应用可暂停等待人类确认，CLI 输出暂停 payload 后以 code 0 退出
- **文件上传**：`--file` flag 自动上传并注入到 inputs
- **流式中止**：SIGINT 信号捕获 → 调用 stopTask API → 优雅退出

### 7. Skills — Agent 集成（`src/commands/skills/`）

为 AI 编码代理（Claude Code / Codex / Cursor 等）安装 SKILL.md：
- 纯委托设计：SKILL.md 不硬编码命令列表，指向 `difyctl help -o json` 动态发现
- 自动检测已安装的 Agent（通过配置目录存在性判断）
- 版本戳记，防止 skill 与 binary 版本漂移

### 8. Version — 版本管理（`src/version/`）

| 文件 | 职责 |
|------|------|
| `info.ts` | 编译时注入版本号/commit |
| `compat.ts` | 后端 API 版本兼容性检查 |
| `enforce.ts` | 最低版本强制升级 |
| `nudge.ts` | 非强制升级提醒（cooldown 机制） |
| `probe.ts` | 远程版本探测 |

---

## 关键设计模式

### 多格式输出

统一输出抽象，所有命令返回 `CommandOutput`，框架层负责格式化：

```
(none)   → 自动列宽的人类表格
-o wide  → 不截断的宽表格
-o json  → 机器可解析 JSON
-o yaml  → YAML 格式
-o name  → 仅 ID（用于 xargs 管道）
-o text  → kubectl-describe 风格
```

### 命令副作用标注

每个命令声明 `effect` 级别供 Agent 安全决策：
- `read` — 只读操作（默认）
- `write` — 写入操作
- `destructive` — 破坏性操作

### 凭据安全

```
优先级：OS Keychain（macOS Keychain / Linux Secret Service / Windows Credential Manager）
降级方案：本地加密 YAML 文件（0600 权限）
```

### 重试策略

- 仅对幂等方法重试：GET / PUT / DELETE
- POST / PATCH 永不重试（可能有副作用）
- 指数退避：300ms × 2^n，上限 30s
- 429 限流：解析 Retry-After 头，等待后重试

### Agent 友好设计

- `difyctl help -o json` 输出完整命令树 + 全局契约
- 结构化错误输出（JSON envelope 到 stderr）
- 确定性退出码
- HITL 协议：暂停不是失败，是"成功但待确认"

---

## 使用场景

| 场景 | 典型命令 |
|------|----------|
| 开发者本地调试应用 | `difyctl run app <id> "test prompt"` |
| CI/CD 自动化测试 | `difyctl run app <id> --inputs '{}' -o json` |
| AI Agent 自动操作 Dify | `difyctl skills install` → Agent 自主调用 |
| 团队成员管理 | `difyctl create member` / `difyctl set member` |
| 多实例切换 | `difyctl use host` / `difyctl use workspace` |
| 应用迁移 | `difyctl export studio-app` → `difyctl import studio-app` |
| 脚本批量处理 | `difyctl get app -o name | xargs -I{} difyctl run app {}` |

---

## 文件结构

```
cli/
├── bin/                         # 入口脚本
├── src/
│   ├── index.ts                 # 主入口
│   ├── framework/               # CLI 框架引擎
│   │   ├── command.ts           # Command 基类
│   │   ├── flags.ts             # 参数解析
│   │   ├── registry.ts          # 命令注册路由
│   │   ├── output.ts            # 多格式输出
│   │   ├── run.ts               # 执行入口
│   │   └── help.ts              # 帮助生成
│   ├── commands/                # 命令实现
│   │   ├── auth/                # 认证命令组
│   │   ├── get/                 # 查询命令组
│   │   ├── describe/            # 详情命令组
│   │   ├── run/                 # 执行命令组
│   │   ├── resume/              # 恢复命令组
│   │   ├── create/ / delete/ / set/  # CRUD 命令组
│   │   ├── use/                 # 上下文切换
│   │   ├── config/              # 配置管理
│   │   ├── export/ / import/    # DSL 导入导出
│   │   ├── env/                 # 环境变量
│   │   ├── skills/              # Agent 技能安装
│   │   └── version/             # 版本信息
│   ├── api/                     # Dify API 客户端
│   ├── http/                    # HTTP 传输层
│   ├── store/                   # 本地持久化
│   ├── auth/                    # 认证上下文
│   ├── cache/                   # 应用信息缓存
│   ├── config/                  # 配置 schema 与加载
│   ├── env/                     # 环境变量注册表
│   ├── errors/                  # 错误码体系
│   ├── help/                    # 帮助主题与 Agent Skill
│   ├── version/                 # 版本管理
│   ├── workspace/               # 工作空间解析
│   ├── limit/                   # 限流逻辑
│   ├── sys/                     # 系统交互（IO/颜色/信号）
│   ├── types/                   # 类型定义
│   └── util/                    # 工具函数
├── scripts/                     # 构建/安装/发布脚本
├── test/                        # E2E 测试
├── package.json
├── README.md
└── ARD.md                       # 架构设计文档
```

---

## 技术选型

| 维度 | 选型 | 原因 |
|------|------|------|
| 语言 | TypeScript | 与 SDK 共享类型定义 |
| 构建 | Vite | 单文件 bundle，启动快 |
| 测试 | Vitest | 单元 + E2E |
| CLI 框架 | 自研 | 轻量、支持多格式输出、Agent 友好 |
| HTTP | 原生 fetch | 零依赖、支持 SSE 流 |
| 凭据 | @napi-rs/keyring | 跨平台 OS Keychain |
| 分发 | Cloudflare R2 | edge 构建 per-commit 发布 |
