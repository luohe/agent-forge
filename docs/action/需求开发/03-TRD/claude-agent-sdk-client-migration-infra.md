# Claude Agent SDK Client 迁移 — 基础设施 TRD

> 状态: 进行中 | 日期: 2026-08-18 | 最近核对: 2026-09-06（运行时主体代码与开发态部署资产已落地；目标环境 release gate、自动空闲回收、配额闭环及 storage-opt 写满验证仍未完成，见 [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md)）

> **当前态与目标态边界：** 旧方向（对象存储 SessionStore + immutable chunk + Redis Wakeup/Input/Event Streams + 全局共享 `agent_worker`）已经从 Agent 专用运行链删除。当前代码已有 Node Agent、Agent Runner、Docker App Runtime、systemd 模板，以及仅供单机/开发使用的 opt-in `agent_node` Compose profile；生产目标仍是 **App 绑定节点 + 宿主机 systemd Node Agent + 每 App 一个 Docker 容器**。下文未有代码或目标环境证据支撑的规格均是待验收目标，不得仅凭本文状态视为已上线。

## 关联文档

- 架构设计: [App 容器运行时架构](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 设计压测: [App 容器运行时压测](./claude-agent-sdk-client-migration-app-runtime-pressure-test.md)
- 术语: [CONTEXT](./CONTEXT.md)
- 数据 TRD: [数据与存储](./claude-agent-sdk-client-migration-data.md)
- 后端 TRD: [后端](./claude-agent-sdk-client-migration-backend.md)
- 前端 TRD: [前端](./claude-agent-sdk-client-migration-frontend.md)
- 集成 TRD: [SDK 与外部集成](./claude-agent-sdk-client-migration-integration.md)
- 接口契约: [Session 接口与数据契约](../05-接口与数据契约/claude-agent-sdk-client-migration-session-contract.md)
- 决策记录: [ADR-7 Node 扩容](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-7扩容以增加-node-为单位不在同一节点地址后挂多个-worker)

## 概述

本文定义 App 容器运行时的部署形态、节点拓扑、进程边界、容器规格、镜像、网络与安全、本地磁盘管理、冷启动与配置变更。核心是一个**基于本地文件、App 绑定机器**的运行时：

- **控制面/DB/Redis 节点**沿用现有 Docker Compose 部署（Console API、通用 Celery worker/beat、PostgreSQL、Redis），不再包含旧 Agent 专用 `agent_worker`。模板另保留 `agent_node` opt-in profile，仅供单机/开发部署，不属于默认生产拓扑。
- **App 节点**的生产目标是独立机器，用**宿主机 systemd** 运行 Node Agent（Python，持有 Docker Socket），并在其 rootful Docker daemon 上按 App 拉起独立容器，容器内运行 Agent Runner 与 Claude Code。
- 两类节点**物理分离**：App 节点不跑 Console API。

本文不覆盖数据模型（见 data TRD）、HTTP/SSE 契约（见 session-contract）、后端路由代理实现与前端（见对应 TRD）。

## 模块结构 / 拓扑

### 节点拓扑

```text
┌───────────────────────────────────────────────┐        ┌──────────────────────────────────────────────────┐
│ 控制面 / DB / Redis 节点（现有 compose）         │        │ App 节点（新增，宿主机 systemd，不跑 Console API）    │
│                                                 │        │                                                    │
│  api (Flask/gevent)  ── Console API / 鉴权      │        │  systemd: agentforge-node-agent.service            │
│  worker / worker_beat (Celery/gevent)           │        │    └─ Node Agent (Python, 持 Docker Socket)         │
│  postgresql  ── nodes / agent_app_instances     │        │         │                                          │
│  redis       ── 心跳/资源/易变实例状态           │        │         ├─ rootful dockerd（仅 Node Agent 访问）    │
│                                                 │        │         │    ├─ App 容器 app_a（非 root, drop caps）  │
│                                                 │        │         │    │    └─ Agent Runner :8080 (127.0.0.1)  │
│                                                 │        │         │    └─ App 容器 app_b ...                    │
│                                                 │        │         └─ /data/agent-apps/{app_id}/ 本地持久盘     │
└───────────────┬─────────────────────────────────┘        └───────────────────────┬──────────────────────────┘
                │  内网 HTTP（仅控制面 IP 可达 Node Agent 端口，无应用层认证）        │
                └────────────────────────────────────────────────────────────────────┘
```

**物理分离的理由（安全边界）：** Node Agent 持有 Docker Socket，等价于宿主机 root；若与对外的 Console API 同机，控制面被攻破即等于宿主机沦陷，击穿多租户边界。因此 App 节点是独立机器，只跑 Node Agent + Docker daemon + App 容器，不暴露 Console API，也不承载对外请求。

### 调用链

```text
浏览器
  → Console API（控制面节点：鉴权、租户边界、按 app_id 查 AppInstance.node_id）
    → Node Agent（App 节点：内网 HTTP，宿主机 systemd）
      → App 容器（Docker，非 root）
        → Agent Runner（容器内 HTTP :8080，随机绑定 127.0.0.1 + Bearer Token）
          → ClaudeSDKClient（每 Session 一个） → Claude Code Runtime
            → 挂载卷（workspace/、claude/）+ 容器默认可写层（runtime/、依赖）
```

- `localhost` 仅用于 Node Agent → 本机容器 Runner 这一跳；控制面与 App 容器不直接连通。

### 部署单元

| 单元 | 运行环境 | 部署方式 | 备注 |
|---|---|---|---|
| Console API / 通用 worker / worker_beat | 控制面节点 | Docker Compose（现有） | 旧 Agent 专用 `agent_worker` 已删除；不要与通用 Celery Worker 混淆 |
| PostgreSQL / Redis | 控制面/DB/Redis 节点 | Docker Compose（现有） | `nodes`、`agent_app_instances` 表 + Redis 易变状态 |
| Node Agent | App 节点宿主机 | systemd unit（新增） | Python，`api/entrypoints/agent_node.py`，与 `api` 共享代码库 |
| App 容器 | App 节点 rootful dockerd | Node Agent 经 Docker SDK 拉起 | 每 App 一个，非 root，内含 Agent Runner |
| App 容器镜像 | App 节点本地镜像库 | 统一构建、节点共享 | 预装 Claude Code runtime 等，镜像层共享 |

## 核心设计

### 1. Node Agent（宿主机 systemd 服务）

- **形态**：一台 Node 一个 Python 进程，代码位于现有 `api/` 工程，entrypoint `api/entrypoints/agent_node.py`。`MODE=agent_node` 执行 `python -m entrypoints.agent_node`，没有 worker 数量。扩容加节点，不在同一个 `AGENT_NODE_INTERNAL_URL` 后面挂多个 worker（[ADR-7](../10-决策记录/claude-agent-sdk-client-migration-app-runtime-decisions.md#adr-7扩容以增加-node-为单位不在同一节点地址后挂多个-worker)）。生产以宿主机 systemd 运行，因其需要 Docker Socket 与宿主机目录访问。
- **职责**：管理 App 容器生命周期（创建/自检/启停/删除）、初始化与读写本地目录、路径与容器归属校验、SSE/上传流式代理、向控制面注册与心跳、资源水位上报。不重做 RBAC，不直连 PostgreSQL（经控制面）。
- **启动注册与心跳**：
  - 启动时向控制面注册 `internal_url`（写 `nodes.internal_url`）。
  - 每 **10 秒**发送一次心跳（写 Redis `agent:node:heartbeat:{node_id}` 与资源水位）。
  - 控制面连续 **3 次丢失心跳（约 30 秒）** 判定该节点不可用，绑定其上的 App 消息/上传/删除返回 409，不自动迁移。
- **启动清理**：扫描并删除本机 `label=agentforge-app` 的旧容器（进程崩溃/重启后可能残留），**保留 `/data/agent-apps/{app_id}` 目录**；清理失效端口占用与过期 Bearer Token；容器按后续请求到达时再重建。
- **并发**：按 `app_id` 加 `asyncio.Lock`，创建容器前再查 Docker label，保证一个 App 只有一个容器。
- **端口**：仅监听内网地址，不绑定公网；靠网络层（安全组/防火墙/iptables）限定仅控制面 IP 可访问。

systemd unit 草案（`最终以实施为准`）：

```ini
# /etc/systemd/system/agentforge-node-agent.service
[Unit]
Description=AgentForge Node Agent
After=network-online.target docker.service
Requires=docker.service

[Service]
Type=simple
User=root                       # 需访问 Docker Socket 与 /data；容器内均非 root
EnvironmentFile=/etc/agentforge/node-agent.env
ExecStart=/opt/agentforge/venv/bin/python -m entrypoints.agent_node
WorkingDirectory=/opt/agentforge/api
Restart=always
RestartSec=3
# 建议：LimitNOFILE、OOMScoreAdjust 由部署环境定
[Install]
WantedBy=multi-user.target
```

> Node Agent 代码的生产分发方式已有 systemd 模板，但最终打包与发布流程仍需目标环境验证。旧方案中 `dify-agent/` 缺失导致的构建问题已由当前独立 `agent-runner` Docker target 解除。

### 2. App 容器规格

- **daemon 形态**：宿主机 **rootful** Docker daemon，**仅 Node Agent** 通过 Docker Socket 访问；容器**不挂载 Docker Socket**。
- **容器内权限收敛**：
  - 非 root 运行，**固定 UID**（与镜像内用户一致，见第 8 点）。
  - `--cap-drop ALL`（drop 全部 capabilities）。
  - `--security-opt no-new-privileges`。
  - **不使用只读 rootfs**：容器默认层可写，坏了重建。
- **写满兜底**：容器默认可写层配置写满上限（`--storage-opt size=` 或底层 quota），防止 Bash/依赖写爆宿主机与其他 App；该层不计入 App 存储配额（App 配额只统计持久目录，见 data TRD）。
- **资源限制**：默认 **2 GB 内存、1 CPU、256 PID**（`--memory`、`--cpus`、`--pids-limit`）；多 Session 不额外排队，超限由 Docker OOM / CPU 节流 / PID 拒绝兜底。
- **网络**：允许**全部外网访问**（第一期不做出站 allowlist）。
- **日志**：`json-file`，单文件 **10 MB、保留 3 个**（`--log-opt max-size=10m --log-opt max-file=3`），仅节点本地。
- **健康检查**：`GET /health`，Docker 每 **30 秒**检查，连续 **3 次失败**标记 unhealthy；**不自动重启**，下次请求到达时重建。
- **标签**：统一打 `label=agentforge-app`（含 `app_id`、`generation`），供启动清理与归属校验。

`docker run` 关键参数草案（业务代码经 `AppRuntime` 端口调用，不直接拼 Docker CLI；此处仅示意语义）：

```text
--user <fixed_uid>
--cap-drop ALL --security-opt no-new-privileges
--memory 2g --cpus 1 --pids-limit 256
--storage-opt size=<limit>            # 默认层写满上限（依赖存储驱动）
--log-driver json-file --log-opt max-size=10m --log-opt max-file=3
--label agentforge-app --label app_id=<app_id> --label generation=<n>
-v /data/agent-apps/{app_id}/workspace:/app-data/workspace
-v /data/agent-apps/{app_id}/claude:/app-data/claude
# 不 -v docker.sock；不 --read-only；端口仅 127.0.0.1 随机绑定
--health-cmd 'curl -fsS http://127.0.0.1:8080/health' --health-interval 30s --health-retries 3
```

### 3. 挂载与运行时环境

- **仅两项以 `-v` 挂宿主持久盘（rw）**：
  - `/data/agent-apps/{app_id}/workspace` → `/app-data/workspace`
  - `/data/agent-apps/{app_id}/claude` → `/app-data/claude`
- `runtime/` 与 pip/npm 依赖**留在容器默认可写层**，不持久，重建即丢（依赖需重装，第一期接受）。
- 运行时环境变量（保证 Claude 数据落持久盘、Bash 安装的依赖可执行）：

```text
cwd=/app-data/workspace
CLAUDE_CONFIG_DIR=/app-data/claude
HOME=/app-data/runtime/home
TMPDIR=/app-data/runtime/tmp
XDG_CACHE_HOME=/app-data/runtime/cache
# pip / npm / PATH / cache 指向可控且在 PATH 内的位置：
PIP_CACHE_DIR=/app-data/runtime/cache/pip
PYTHONUSERBASE=/app-data/runtime/home/.local      # pip install --user 可执行
NPM_CONFIG_CACHE=/app-data/runtime/cache/npm
NPM_CONFIG_PREFIX=/app-data/runtime/home/.npm-global
PATH=/app-data/runtime/home/.local/bin:/app-data/runtime/home/.npm-global/bin:<镜像默认 PATH>
```

- **Probe #1（阻塞项）**：实施前必须在容器内验证 Claude 核心/Session 数据只写 `CLAUDE_CONFIG_DIR`（claude/）与 workspace/，不写默认层其他位置——这是“claude/ 不丢”承诺能否兑现的唯一验证点；若发现写到默认层其他路径，须将该路径纳入持久挂载。

### 4. 基础镜像

- **预装内容**（系统级依赖，供容器内 Bash/Claude 直接使用）：
  - Claude Code runtime（随 `claude-agent-sdk` 固定版本 bundled）；
  - Python 3.12 + `uv` + `pip`；
  - Node.js 22 + `npm` + `pnpm`；
  - Git、`curl`/`wget`、`ripgrep`、`jq`、`gcc`/`g++`/`make`。
- **镜像统一构建、节点共享**：同一镜像 tag 在各 App 节点复用，镜像层共享，冷启动只在“镜像已缓存”前提下计时。
- **版本固定**：`api/pyproject.toml` 锁 `claude-agent-sdk==0.2.152`（bundled Claude Code runtime 2.1.259），`uv sync --frozen` 构建；Probe 通过后再决定是否移除现镜像里未锁定的全局 `@anthropic-ai/claude-code` npm 安装，避免 bundled runtime 与全局 CLI 版本漂移。
- 用户级安装（`pip install --user`、`npm i -g` 到用户前缀）落默认层，重建即丢；系统级由镜像预装保证可用。

### 5. 网络与安全（各跳）

| 跳 | 传输 | 认证 | 边界手段 |
|---|---|---|---|
| 浏览器 → Console API | HTTPS | Console 登录态 + RBAC | 唯一做租户/owner 鉴权处 |
| Console API → Node Agent | 内网 HTTP | **无应用层认证** | 网络层限定仅控制面 IP 可达；Node Agent 端口**不暴露公网** |
| Node Agent → Runner | `127.0.0.1:{随机端口}` | per-container **随机 Bearer Token** | Runner 只服务本容器 app_id，端口仅绑 loopback |

- Runner 监听容器内 `:8080`，宿主侧随机绑定到 `127.0.0.1:{随机端口}`（不绑 `0.0.0.0`），Token 由 Node Agent 创建容器时注入、进程内持有，不落库、不写日志。
- Provider API Key、内部 Token、App ID 等由 Node Agent 在创建容器时注入容器环境，不写入 workspace 配置文件；第一期接受被容器内 Bash/MCP/插件读取的风险。

### 6. 本地磁盘与配额

- 目录：`/data/agent-apps/{app_id}/`（`workspace/` + `claude/` 持久，`runtime/` 在默认层）。
- **节点保护**：节点剩余空间 **< 总量 10% 或 < 20 GB** 时进入保护状态，不分配新 App、不接受上传。
- **单 App 配额当前态**：配置项 `AGENT_APP_SOFT_QUOTA_BYTES` 默认 **5 GB**，并已有 maintenance 状态与写入拒绝的基础结构；尚未形成历史方案中的 **10–12 GB / >12 GB** 分段门禁、自动用量扫描和恢复闭环。分段阈值只能作为后续目标，不能视为当前实现。
- 容器默认层写满由 Docker `storage-opt`/quota 单独兜底，不计入 App 配额。

### 7. 冷启动

- 配置项 `AGENT_APP_CONTAINER_IDLE_SECONDS` 默认 1800 秒，但当前未发现周期任务按该阈值自动停止并删除 App 容器；“空闲 30 分钟停删、目录保留”仍是目标态。
- 当前请求可在**原节点**通过 ensure/recreate 链重建容器并挂载原目录，`ClaudeSDKClient` 按需 resume；目标环境冷启动行为仍需 release gate 验证。
- **在镜像已缓存前提下接受重建的几秒延迟**；前端在此期间展示“启动中”态（进页查一次 + SSE 驱动状态，见前端 TRD）。
- 相关超时（见架构第 14 节）：容器创建/启动 2 分钟；文件上传 5 分钟；普通状态/Session API 30 秒；SSE 无总时长限制，靠连接超时 + 15 秒心跳。

### 8. 存储与 UID 对齐

- 容器内使用**固定 UID**（沿用镜像内非 root 用户，如现镜像 `dify` UID 1001，或迁移专用固定 UID，实现时定并全节点一致）。
- Node Agent 创建 App 时初始化持久目录 `workspace/`（含 `.claude`、`uploads`）与 `claude/`，并 **chown 到该固定 UID**，使容器内非 root 用户对挂载卷可读写；权限 0755。
- 该方案在目标文件系统（含第二期 NAS 卷预留）上属主对齐有效性需在实现中验证（对应压测 G-9-a）。

### 9. 运行时后端抽象

- 业务代码不直接调用 Docker SDK，统一经 `AppRuntime` 端口（`ensure_instance/start/stop/inspect/destroy`）。
- 第一期实现 `DockerAppRuntime`；后续可替换为 OpenSandbox/gVisor/Kata 等，替换时保持 App→Node 绑定、目录布局、Session 路由与前端契约不变。

## 修改清单

> 以下为建议改动，**最终以实施为准**。

| 文件 / 目录 | 变更 | 原因 |
|---|---|---|
| 历史 `dify-agent/` 构建依赖 | 已由 `api/Dockerfile` 的独立 `agent-runner` target 与 runner dependency group 取代 | 不再是当前构建阻塞项 |
| `api/Dockerfile` | 作为 App 容器镜像基线：确认/补齐 Claude Code runtime、`pnpm`、`ripgrep`、`jq`、`gcc/g++/make`；固定容器 UID；对齐 `CLAUDE_CONFIG_DIR`/`HOME`/`TMPDIR`/`XDG_CACHE_HOME`/pip/npm/PATH；Probe 通过后处理全局 `@anthropic-ai/claude-code` 安装 | App 容器镜像预装与运行时环境 |
| `api/entrypoints/agent_node.py` | Node Agent 独立 entrypoint已落地（注册/心跳/容器生命周期/路由代理/文件读写） | 生产由宿主机 systemd 启动；开发可用 opt-in Compose profile |
| `api/entrypoints/agent_worker.py` | 旧 Agent 专用全局 Worker 已删除 | 被容器内 Agent Runner + Node Agent 取代 |
| `api/docker/entrypoint.sh` | 已移除 `MODE=agent_worker`，并保留 `agent_runner` / `agent_node` 分派 | 当前运行时入口 |
| `docker/docker-compose-template.yaml` | 旧 `agent_worker` 已删除；新增受 profile 保护的 `agent_node`，只用于单机/开发 | 生产仍采用独立 App 节点 systemd |
| `docker/docker-compose.yaml`（生成产物） | 经 `docker/generate_docker_compose` 从模板重新生成，不手改 | 该文件由模板生成 |
| `docker/.env.example` | 已切换到 Node Agent / Runner 配置；开发 profile 仍可注入 Provider 凭证 | 与当前开发部署链对齐 |
| `docker/agent-node/agent-node.service`、`agent-node.env.example` | systemd unit 与环境模板已落地 | App 节点生产部署资产 |
| App 节点 Node Agent 部署脚本 / venv 打包（新增，路径以实现为准） | 分发 Node Agent 代码与 Python 环境到 App 节点 | 与控制面镜像分发解耦 |
| `AppRuntime` / `DockerAppRuntime`（后端 TRD 覆盖） | 运行时后端抽象与 Docker 实现 | 容器生命周期编排 |

## 配置变更

### Node Agent（App 节点，`/etc/agentforge/node-agent.env`）

| 变量 | 示例 | 说明 |
|---|---|---|
| `AGENT_NODE_ID` | `node-a` | 部署时固定的节点身份，写 `nodes.node_id` |
| `AGENT_CONTROL_PLANE_URL` | `http://control-plane:5001` | 控制面地址，用于注册与心跳 |
| `AGENT_NODE_INTERNAL_URL` | `http://10.0.0.12:5002` | 本节点内网地址，注册到 `nodes.internal_url`，仅控制面 IP 可达 |
| `AGENT_APPS_ROOT` | `/data/agent-apps` | 本地持久目录根 |

### App 容器（由 Node Agent 创建时注入，不写 workspace 配置）

| 变量 | 说明 |
|---|---|
| `CLAUDE_CONFIG_DIR` / `HOME` / `TMPDIR` / `XDG_CACHE_HOME` | 运行时目录（见核心设计第 3 点） |
| `PIP_CACHE_DIR` / `PYTHONUSERBASE` / `NPM_CONFIG_CACHE` / `NPM_CONFIG_PREFIX` / `PATH` | 依赖安装与可执行路径 |
| Provider API Key / 内部 Token / `app_id` / Runner Bearer Token | 凭证与身份，仅进程/环境注入，不落库不写日志 |

### 镜像构建

| 变量 | 说明 |
|---|---|
| `dify_uid` | 容器固定 UID（现为 1001），全节点一致 |
| `claude-agent-sdk==0.2.152` | `pyproject.toml` 版本锁，bundled Claude Code runtime 2.1.259，`uv sync --frozen` |

### 移除的旧配置（清理阶段）

- compose `agent_worker` 服务及 `AGENT_WORKER_CONCURRENCY`、`AGENT_WORKER_GRACEFUL_TIMEOUT`、`CLAUDE_CLI_PATH` 已从旧 Agent 专用运行链删除。开发态 `agent_node` profile 当前仍支持显式注入 Provider 凭证；这不代表生产允许无边界的全局 fallback。
- 旧 infra 的 Redis Streams（Wakeup/Input/Event）MAXLEN/TTL、受控 HOME（`AGENT_RUNTIME_HOME`）、Dify Storage SessionStore 挂载、`AGENT_SESSION_*` 系列参数。

## 验证方式

- **构建链路**：验证当前独立 `agent-runner` target 可按锁文件成功构建；预装工具（python3.12/uv、node22/npm/pnpm、git、ripgrep、jq、gcc/g++/make）在容器内可执行。旧 `dify-agent/` 缺失不再是当前阻塞。
- **容器安全规格**：`docker inspect` 确认非 root 固定 UID、`CapDrop=ALL`、`no-new-privileges`、无 docker.sock 挂载、非只读 rootfs、`--memory`/`--cpus`/`--pids-limit`/`--storage-opt`/日志上限生效；默认层写满、OOM、PID 超限下失败可观测。
- **挂载与运行时环境（对应 Probe，容器内执行）**：`cwd`/`CLAUDE_CONFIG_DIR`/`HOME`/`TMPDIR`/`XDG_CACHE_HOME` 生效；**Probe #1** 确认 Claude 只写 claude/ 与 workspace/；容器删除重建后 claude/ 原 Session 可 resume；Bash 安装到默认层的 pip/npm 依赖可执行且在 PATH 内；Stop/disconnect 后无残留 Claude 子进程。
- **Node Agent 生命周期**：systemd 启停正常；启动注册 `internal_url`、10s 心跳、控制面 3 次丢失（约 30s）判不可用；启动清理 `label=agentforge-app` 旧容器且保留目录；按 app_id 加锁保证一 App 一容器。
- **网络隔离**：Node Agent 端口仅控制面 IP 可达、公网不可达；Runner 仅 `127.0.0.1` 随机端口、需 Bearer Token；错误 Token / 跨 app_id 访问被拒。
- **磁盘与配额（目标环境待验）**：验证节点低水位保护、当前默认 5 GB soft quota 与 maintenance 写入拒绝；若后续采用分段硬阈值，须另行冻结契约和恢复流程。
- **冷启动与自动回收（目标环境待验）**：先补齐按 1800 秒阈值执行的自动停删调度，再验证请求到达后的重建、resume、前端“启动中”态与超时。

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| 历史 `dify-agent/` 目录依赖 | 旧 Dockerfile 方案无法构建 | 当前已由独立 `agent-runner` target 取代；继续通过目标环境镜像构建门禁验证 |
| **普通 Docker 共享宿主机内核，开放 Bash 与任意执行下存在逃逸风险** | 容器逃逸可波及宿主机与同节点其他 App | 第一期显式接受；已收敛为非 root + drop ALL caps + no-new-privileges + 不挂 socket + rootful daemon 仅 Node Agent 访问 + App 节点物理隔离于控制面；第二期评估 gVisor/Kata 等强沙箱 |
| **本地文件是唯一副本** | 节点磁盘损坏不可恢复，节点不可用则该 App 不可用 | 第一期显式接受，不自动迁移；第二期做 NAS/对象存储同步与灾备 |
| **容器默认可写层写爆** | Bash/依赖写满可影响宿主机与其他 App | 默认层配置写满上限（`storage-opt`/quota）；节点级剩余空间保护（<10%/<20GB）兜底 |
| Node Agent 持 Docker Socket ≈ 宿主机 root | 若与 Console API 同机将击穿多租户边界 | App 节点与控制面/DB/Redis 节点物理分离，App 节点不跑 Console API |
| 内网无应用层认证 | 端口暴露即等于可操控该节点容器与文件 | 网络层限定仅控制面 IP，Node Agent 端口不暴露公网；Runner 用 loopback + 随机 Bearer Token |
| 容器默认层不持久 | runtime 与依赖重建后丢失，需重装 | 第一期接受；系统级依赖由镜像预装，用户级依赖重建重装；靠 Probe #1 确认 claude/ 不在默认层 |
| API Key 注入容器 | 可能被 Bash/MCP/插件读取或外传 | 第一期显式接受；不写 workspace 配置、不落日志；第二期做凭证代理/最小化注入 |
| 容器 OOM | 可能中断该 App 多 Session 并行运行 | 2GB/1CPU/256PID 默认额度 + 失败可观测；不自动重启，下次请求重建 |
| 冷启动重建延迟 | 空闲后首条消息有几秒等待 | 镜像节点共享缓存 + 前端“启动中”态；容器创建超时 2 分钟 |
