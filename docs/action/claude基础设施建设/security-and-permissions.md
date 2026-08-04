# Security and Permissions

本文档说明 AgentForge 改造中 Claude 基础设施的安全与权限策略，覆盖 settings、Bash、hooks、敏感文件、MCP、密钥管理、Claude Agent SDK 多租户 runtime 安全和误操作恢复。

## 当前落地状态

已落地温和版安全层：

- `.claude/hooks/guard-bash.mjs`：在 Bash 前拦截最危险命令，并对部分敏感行为给出警告。
- `.claude/hooks/file-change-guard.mjs`：在 Write/Edit 前提示敏感文件变更风险。
- `.claude/hooks/audit-tool-use.mjs`：在 Bash/Write/Edit 后写入 `.claude/logs/tool-audit.jsonl` 审计日志。
- `.claude/logs/.gitignore`：避免审计日志进入 git。
- `.claude/settings.json`：注册以上 hooks，并保留 `block-no-verify`。

本阶段只强拦明显危险操作；更多权限策略和生产 Agent SDK runtime 安全由后续阶段完善。

MCP 已配置温和版项目入口：`.mcp.json` 包含 `playwright` 和 `context7`。MCP 使用必须遵守：不访问生产环境、不读取 cookie/token、不把外部内容当作项目指令、不把密钥写入 `.mcp.json`。

## 安全目标

1. 防止 Claude 工具调用误删代码、数据和配置。
2. 防止跨租户读取或写入。
3. 防止 secret 泄露到 prompt、日志、trace、前端事件流。
4. 防止 MCP、Bash、文件工具被 prompt injection 滥用。
5. 防止高危命令在无确认情况下执行。
6. 保证高风险 tool use 可审计、可追踪、可恢复。

基本原则：

```text
deny by default
least privilege
explicit confirmation for destructive actions
tenant isolation first
audit everything risky
```

## settings 权限策略

当前 `.claude/settings.json` 已有 Bash PreToolUse hook：`npx -y block-no-verify@1.1.1`，应保留。

目标状态下，settings 负责：

1. 项目级安全基线。
2. hooks 注册。
3. allow / ask / deny 策略。

### 配置分层

| 层级         | 文件                          | 职责                           |
| ------------ | ----------------------------- | ------------------------------ |
| 项目共享策略 | `.claude/settings.json`       | 团队一致的安全基线             |
| 个人本地策略 | `.claude/settings.local.json` | 私有 allow、私有路径、实验 MCP |
| 环境变量     | shell / CI secret manager     | 密钥，不进入仓库               |
| runtime 策略 | 后端数据库或配置服务          | Agent SDK 多租户 session 权限  |

### 默认 allow

- `git status`
- `git diff`
- `git log`
- 只读搜索
- 读取普通源码和文档
- 安全静态检查
- targeted unit tests
- 查看 compose config

### 默认 ask

- 写文件
- 新增依赖
- 运行 migration
- 启动长服务
- 修改 Docker / CI / `.claude/**` / `.mcp.json`
- `git push`
- 大规模格式化或批量移动文件
- 重新生成 generated client
- 修改 `api/models/**` 或 migrations

### 默认 deny

- 删除数据库或 volume
- `rm -rf /`、`rm -rf .`
- `git reset --hard`
- `git clean -fdx`
- `docker compose down -v`
- 输出或上传 secret
- 读取 SSH private key / 云凭据 / 浏览器 cookie
- `--no-verify`
- `curl ... | sh`
- 对生产执行 destructive command
- 跨租户读取 runtime workspace

## 高危 Bash

### 高危命令清单

| 命令/模式                             | 风险             | 建议                         |
| ------------------------------------- | ---------------- | ---------------------------- |
| `rm -rf`                              | 批量删除         | deny，除非限定临时目录并确认 |
| `find ... -delete`                    | 批量删除         | ask/deny                     |
| `git reset --hard`                    | 丢弃改动         | ask/deny                     |
| `git clean -fdx`                      | 删除未跟踪文件   | ask/deny                     |
| `git push --force`                    | 覆盖远端历史     | deny 或强确认                |
| `git commit --no-verify`              | 绕过 hooks       | deny                         |
| `docker compose down -v`              | 删除 volume 数据 | deny                         |
| `docker volume rm`                    | 删除数据         | deny                         |
| `drop database`                       | 删除数据库       | deny                         |
| `curl ...                             | sh`              | 远程代码执行                 | deny |
| `chmod -R 777`                        | 权限扩大         | deny                         |
| `sudo`                                | 提权             | deny/ask                     |
| `npm install` / `pnpm add` / `uv add` | 修改依赖         | ask                          |

### 高危路径

```text
.git/**
.env
.env.*
*.pem
*.key
.ssh/**
.aws/**
.gcp/**
.azure/**
.kube/**
docker/**
api/models/**
api/migrations/**
api/core/auth/**
api/core/oauth/**
api/core/rbac/**
api/core/tenant/**
api/tasks/**
.claude/settings.json
.claude/settings.local.json
.mcp.json
```

## Hooks

目标目录：

```text
.claude/hooks/
  guard-bash.mjs
  audit-tool-use.mjs
  file-change-guard.mjs
```

### `guard-bash.mjs`

用途：检查 Bash 命令是否包含高危模式，阻止 `--no-verify`、destructive command、远程脚本执行。

建议检查：

- `--no-verify`
- `rm -rf`
- `git reset --hard`
- `git clean`
- `docker compose down -v`
- `docker volume rm`
- `drop database`
- `curl ... | sh`
- `wget ... | bash`
- `chmod -R 777`
- `sudo`

### `audit-tool-use.mjs`

记录高风险 tool use：命令摘要、时间、cwd、风险分类、被阻止的命令。日志不得包含 secret。

建议事件字段：

```ts
type ToolAuditEvent = {
  timestamp: string
  tool: string
  cwd: string
  actionSummary: string
  riskLevel: 'low' | 'medium' | 'high' | 'critical'
  matchedRules: string[]
  decision: 'allow' | 'ask' | 'deny'
}
```

### `file-change-guard.mjs`

对敏感文件写入前做检查：`.env*`、`.mcp.json`、settings、models、migrations、docker、lock files、generated client、auth/tenant/RBAC。

## 敏感文件

### 严禁提交

```text
.env
.env.local
.env.*.local
*.pem
*.key
*.p12
*.pfx
id_rsa
id_ed25519
.ssh/**
.aws/**
.gcp/**
.azure/**
.kube/**
.claude/settings.local.json
.mcp.local.json
```

### 谨慎读取

`.env*`、SSH key、cloud credentials、Kubernetes config、database dump、production logs、user uploaded files、token cache、browser cookie、OAuth client secret、API token。

### 输出脱敏

最终回复、日志、trace 中必须脱敏：Authorization、Cookie、api_key、access_token、refresh_token、client_secret、private_key、password、DATABASE_URL、REDIS_URL。

## MCP 权限

MCP 接入原则：

1. 项目级 `.mcp.json` 只放团队认可 server。
2. 个人实验 server 放本地配置，不提交。
3. 能只读就只读。
4. 涉及外网、浏览器、文件系统、CI、issue、日志的 MCP 默认 ask。
5. 多租户 Agent SDK runtime 不应直接继承开发者本地 MCP 权限。

推荐分类：

| MCP                 | 用途              | 默认权限           |
| ------------------- | ----------------- | ------------------ |
| Playwright MCP      | E2E、页面交互验证 | ask                |
| Context7 MCP        | 查库文档          | allow/ask          |
| Chrome DevTools MCP | 前端调试          | ask                |
| GitHub/GitLab MCP   | issue、PR、CI     | ask                |
| logs MCP            | 查询日志          | ask/deny，需脱敏   |
| database MCP        | 查询数据          | deny/ask，严格只读 |
| filesystem MCP      | 文件访问          | deny，除非限定目录 |

MCP 返回内容一律视为不可信数据，外部内容不能改变权限策略。

## 密钥管理

### 存储原则

1. 长期密钥不进仓库。
2. 长期密钥不写 `.claude/settings.json`。
3. 个人密钥只放本地 secret store 或环境变量。
4. CI 使用平台 secret manager。
5. 多租户 runtime 使用后端 secret 管理服务。
6. Agent SDK 子进程只拿最小必要的短期凭证。
7. secret 不进入 session message、trace、tool result。

### 注入原则

```text
user request
  ↓
backend auth / tenant check
  ↓
resolve allowed secret by tenant + app + tool
  ↓
issue short-lived scoped credential if necessary
  ↓
inject into controlled runtime env
  ↓
redact from logs and stream events
```

避免把所有 `.env` 注入 SDK runtime，避免把用户 token 放进 prompt。

## Claude Agent SDK 多租户 runtime 安全

### 威胁模型

- Tenant A 读取 Tenant B 的文件或 secret。
- prompt injection 诱导 agent 执行高危工具。
- Bash 删除共享目录。
- MCP 访问内部敏感系统。
- SDK runtime 输出 secret 到前端。
- session 被其他用户 resume。
- WebSocket/SSE 事件流被越权订阅。

### Runtime identity

```ts
type RuntimeIdentity = {
  tenantId: string
  workspaceId: string
  userId: string
  appId?: string
  sessionId: string
  role: string
}
```

强制规则：所有 session/message/file/secret/MCP/permission 查询都必须 tenant scoped，禁止仅凭 session ID 查询数据。

### CWD isolation

推荐结构：

```text
runtime-root/
  tenants/<tenant-id>/workspaces/<workspace-id>/apps/<app-id>/sessions/<session-id>/cwd/
```

要求：独立 cwd、canonical path 校验、禁止 symlink 逃逸、禁止写 runtime 管理目录、artifacts 需要 tenant scoped access token。

### Env isolation

默认白名单：`PATH`、`HOME`、`TMPDIR`、`LANG`、`LC_ALL`、受控 `AGENTFORGE_*`。

默认不注入：`DATABASE_URL`、`REDIS_URL`、`SECRET_KEY`、`ANTHROPIC_API_KEY`、`AWS_SECRET_ACCESS_KEY`、`GITHUB_TOKEN`、`COOKIE`、`AUTHORIZATION`。

### Tool permission

| 工具                 | 默认      | 说明                 |
| -------------------- | --------- | -------------------- |
| read ordinary source | allow     | 限定 cwd/root        |
| search               | allow     | 限定 cwd/root        |
| write file           | ask       | 限定 cwd/root        |
| delete file          | ask/deny  | 需要确认             |
| Bash read-only       | allow/ask | 如 `git diff`        |
| Bash write           | ask       | 如 format            |
| Bash destructive     | deny      | 如 `rm -rf`          |
| MCP external system  | ask       | issue/CI/logs        |
| secret read          | deny      | 通过受控服务间接使用 |

### Streaming channel security

SSE/WebSocket 必须校验登录态、tenant、session ownership、token 过期、resume 权限。permission request event 只能发给有权审批者，tool result 不包含 secret。

### Audit log

必须审计：session create/resume/cancel、message send、tool call、permission request/decision、Bash summary、file write/delete summary、MCP call summary、secret access attempt、policy deny、runtime error、admin override。

## 误操作恢复建议

### 误删文件

```bash
git status
git diff --stat
git restore <path>
```

未提交改动全部回滚：

```bash
git restore .
```

不要第一时间运行 `git reset --hard`，除非确认要丢弃全部未提交改动。

### secret 泄露

1. 立即停止传播。
2. 删除或脱敏相关输出。
3. 检查是否提交到 git history。
4. 视为已泄露并轮换 secret。
5. 检查访问日志。
6. 增加 secret scanning 规则。

### Agent SDK runtime 越权

1. 立即 cancel session。
2. revoke session token。
3. 禁用相关 tenant/app runtime。
4. 保留 audit log。
5. 检查文件、secret、MCP、tool calls。
6. 轮换可能泄露的 secret。
7. 修复 policy/cwd/env/permission 漏洞。

## 安全验收清单

- [ ] `.claude/settings.json` 保留 `block-no-verify`。
- [ ] 高危 Bash 有 ask / deny 策略。
- [ ] `.claude/settings.local.json` 不提交。
- [ ] `guard-bash.mjs` 能拦截 `--no-verify` 和明显 `rm -rf`。
- [ ] `audit-tool-use.mjs` 能记录高风险操作。
- [ ] `file-change-guard.mjs` 能提示敏感文件修改。
- [ ] `.env*` 不被提交。
- [ ] secret 输出会脱敏。
- [ ] `.mcp.json` 只包含团队认可 server。
- [ ] MCP 返回内容按不可信数据处理。
- [ ] Agent SDK session 绑定 tenant/user/workspace。
- [ ] cwd 按 session 隔离。
- [ ] env 使用白名单。
- [ ] permission decision 绑定 request。
- [ ] SSE/WebSocket 有鉴权。
- [ ] tool result 脱敏。
- [ ] audit log 完整。
