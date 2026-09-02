# Agent Runtime 应用级沙箱路线规划

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本路线图已废弃（方案变更），2026-09-02 归档。** 本文整份基于旧架构（共享全局 Worker + Claude CLI subprocess）编写，该执行方案已被 app-runtime 容器化方案取代。经代码核实：
> - **文件系统隔离、进程隔离、最小环境变量、资源限制（S0/S1 大部分 P0 目标）已由 app-runtime 天然实现**——每 App 独立 Docker 容器、非 root（uid1001）、`cap_drop=ALL`、`no-new-privileges`、CPU/内存/PID 限制、只挂 workspace、禁挂 Docker socket、symlink 逃逸防护（见 `api/core/agent_sdk/adapters/docker_app_runtime.py`、`node/local_file_store.py`）。文档 §6 的 `SandboxRunner` 端口已被 `AppRuntime`/`DockerAppRuntime` 落地取代。
> - **仍真实存在的安全缺口（网络出口隔离 + workspace 目录配额）已转独立需求承接**：见 [agent-runtime-network-quota-hardening](../01-需求池/agent-runtime-network-quota-hardening.md)。
> - 文档描述的"旧 Worker + subprocess 现状"随 [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md) 退役后将完全不成立。
>
> 本文仅作历史参考（威胁建模、安全不变量 §4、测试矩阵 §8 仍有参考价值），不代表当前架构或待办。

## 关联文档

- 总体路线图: [roadmap](../00-总体规划/roadmap.md)
- 缺口承接需求: [agent-runtime-network-quota-hardening](../01-需求池/agent-runtime-network-quota-hardening.md)
- 旧链退役需求: [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md)
- 当前运行时架构: [app-runtime-architecture](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- Agent SDK MVP PRD（旧方案已废弃归档）: [agent-sdk-mvp](./agent-sdk-mvp-legacy/02-PRD-agent-sdk-mvp.md)
- Agent SDK MVP TRD（旧方案已废弃归档）: [agent-sdk-mvp](./agent-sdk-mvp-legacy/03-TRD-agent-sdk-mvp.md)
- Agent SDK MVP 架构设计（旧方案已废弃归档）: [agent-sdk-mvp-codebase-design](./agent-sdk-mvp-legacy/04-agent-sdk-mvp-codebase-design.md)
- Agent SDK MVP 测试验收（旧方案已废弃归档）: [agent-sdk-mvp](./agent-sdk-mvp-legacy/08-agent-sdk-mvp.md)

---

## 1. 背景与现状

Claude Agent 当前不直接运行在 Flask API 进程中。执行链路为：

```text
Web / Service API
  → Flask API 创建 Message 与 TaskPayload
  → Redis agent_tasks 队列
  → 独立 Agent Worker asyncio 进程
  → 每次执行创建独立 Claude CLI subprocess
  → Redis Streams
  → Flask SSE
```

当前已经具备以下隔离能力：

- API 与 Agent runtime 进程隔离。
- 每个任务使用独立 Claude CLI subprocess。
- 每个 Agent App 使用独立工作目录 `${AGENT_WORKSPACE_ROOT}/{app_id}`。
- App ID 使用 UUID 校验并拒绝路径穿越字符。
- 执行前由 Worker 从数据库重建 App、Agent、Config Snapshot、Conversation、Message 的可信 owner chain，不信任 Redis payload 中的租户字段。
- Anthropic 凭证按可信 tenant 在 Worker 运行时解析，不进入 Redis TaskPayload。
- Agent 配置可限制 `permission_mode`、allowed tools 与 disallowed tools，并禁止 `bypassPermissions`。
- Worker 有全局并发上限、停止信号和 subprocess SIGTERM/SIGKILL 生命周期控制。

当前隔离属于**逻辑边界、进程边界与工作目录边界**，不能等同于操作系统级安全沙箱：

- 多个 App 的 Claude CLI subprocess 运行在同一 Agent Worker 容器/主机、同一 OS 用户下。
- `cwd` 只是默认工作目录，不会阻止绝对路径访问或跨 workspace 访问。
- subprocess 当前继承 Agent Worker 的完整环境变量集合。
- 多个 App 共享 Agent Worker 的网络出口。
- 当前没有 per-App CPU、内存、进程数、磁盘和网络配额。
- 当前没有 per-App 容器、独立 UID/GID、namespace、seccomp 或 microVM 边界。

---

## 2. 目标

构建可渐进落地的 Agent Runtime 应用级沙箱，使每个 Agent App 的执行在文件系统、凭证、网络、进程和资源使用方面具有明确、可验证的边界。

目标能力：

1. 一个 App 不能读取或修改其他 App 的 workspace。
2. Agent subprocess 只能看到运行所需的最小环境变量和凭证。
3. 高风险工具调用受到显式策略、审批与审计约束。
4. 每个 tenant/App 有独立资源预算，避免单个 Agent 耗尽 Worker 资源。
5. 网络出口可按 tenant/App/tool 设置 allowlist 与审计。
6. 沙箱异常、越权尝试和资源超限可观测、可追责、可终止。
7. Docker、自托管和未来托管环境使用一致的策略模型，运行时实现可以不同。

## 3. 非目标

本规划不在首个迭代中实现：

- 完整通用云开发环境。
- 任意语言编译与长时间后台服务托管。
- 完整 Kubernetes 多集群调度平台。
- 绝对防御宿主机或容器运行时的零日漏洞。
- 将所有 Agent App 永久绑定独立常驻容器。

---

## 4. 安全边界与不变量

### 4.1 租户与身份

- Worker 必须继续从数据库重建可信 owner chain，不使用 payload 中的 `tenant_id` 做授权依据。
- TaskPayload 不允许携带 API key、provider credential 或宿主机 secret。
- Runtime credential 必须按可信 tenant 和 Config Snapshot 解析，并按任务临时注入。
- 审计事件必须包含 tenant_id、app_id、agent_id、conversation_id、task_id 和 config_snapshot_id。

### 4.2 文件系统

- 每个 App 独占一个 workspace 根目录。
- Agent runtime 不得看到其他 App 的 workspace。
- 系统目录、API 源码、宿主机路径和平台存储默认只读或不可见。
- 所有持久文件必须位于受控 workspace/drive 内。
- 必须限制单文件大小、workspace 总容量、文件数量和 inode 使用量。
- 路径解析必须使用 canonical path 并验证最终路径仍在授权根目录内，覆盖符号链接逃逸场景。

### 4.3 环境与凭证

- 禁止直接 `os.environ.copy()` 传入 Agent subprocess。
- 使用 allowlist 构造最小环境，只包含 CLI 运行必需字段、代理配置和本任务临时凭证。
- 凭证在任务结束后不得持久化到 workspace、日志、Redis 或数据库 metadata。
- 错误信息和审计日志必须对 token、API key、Authorization header 做脱敏。

### 4.4 工具与权限

- `bypassPermissions` 永久禁止进入生产策略。
- 工具默认拒绝，按 Agent 配置与平台策略求交集后生成最终 allowed/disallowed tools。
- 写文件、执行命令、访问网络、安装依赖、删除文件等高风险动作必须支持审批策略。
- 前端确认不是唯一安全边界；Worker/沙箱执行器必须重新验证批准记录。

### 4.5 网络

- 默认阻止不必要的出站访问。
- 支持平台级、tenant 级、App 级域名/IP allowlist。
- 禁止访问云 metadata、Docker socket、localhost 管理端口及内网保留地址，除非显式授权。
- HTTP(S) 请求应经统一 egress proxy，记录目标、工具、task 与响应状态。

### 4.6 资源

- 每个 App/tenant 必须有限制：并发任务、CPU、内存、进程数、执行时长、磁盘、网络流量和 token budget。
- 达到限制后必须可预测地终止任务并产生结构化错误事件。
- Worker shutdown 必须终止残余 sandbox/CLI 进程，不能留下孤儿进程。

---

## 5. 分阶段路线

### S0：最小环境与路径加固

**目标：** 在不引入新容器编排层的前提下，降低共享 Worker 中最直接的跨 App 风险。

任务：

- 将 ClaudeAdapter 的 subprocess env 从完整继承改为最小 allowlist。
- 统一 workspace root 配置，区分 dev 与 Docker 默认路径。
- 增加 canonical path、symlink escape 和跨 App 路径测试。
- 为 workspace 增加容量、文件数与单文件上限。
- 明确 allowed/disallowed tools 的平台策略与 Agent 配置合并规则。
- 增加高风险工具审批记录的 Worker 端复核。
- 增加 secret redaction 测试。

验收：

- 子进程看不到未列入 allowlist 的 Worker secret。
- 跨 workspace 读写和 symlink 逃逸测试被阻止。
- 工具权限绕过与伪造批准记录测试失败关闭。

### S1：每任务容器沙箱

**目标：** 每个运行任务进入独立的短生命周期容器，建立 OS 级文件系统、进程和资源边界。

任务：

- 引入 `SandboxRunner` 端口，AgentWorker 不直接创建 Claude CLI subprocess。
- 实现 Docker SandboxRunner：
  - rootless/non-root 用户；
  - 只读 root filesystem；
  - 仅挂载当前 App workspace；
  - `no-new-privileges`；
  - capability drop；
  - seccomp/AppArmor 配置；
  - CPU、内存、PID、执行时间限制；
  - 禁止挂载 Docker socket；
  - 任务结束强制销毁容器。
- 定义容器内 Claude CLI 版本与启动协议。
- 将 stdout/stderr/event 转换和 stop signal 接入现有 Worker 协议。

验收：

- App A 容器内不可见 App B workspace。
- 容器不可读取宿主机/API 源码和 Docker socket。
- 资源超限、超时、停止均能回收容器且无孤儿进程。
- 现有 SSE、session resume 和消息持久化契约不变。

### S2：网络出口隔离

**目标：** 所有 sandbox 网络访问经过受控出口。

任务：

- Sandbox 默认无网络或仅连接 egress proxy。
- 实现 DNS、域名、IP/CIDR 与端口策略。
- 阻止 SSRF 到 localhost、metadata 与内部控制面。
- 为 MCP、HTTP 工具和依赖下载定义独立策略类别。
- 记录每次出站请求的 task、工具、目的地、结果和耗时。

验收：

- 未授权域名与内网地址访问被阻止。
- 授权域名访问正常且具有审计记录。
- DNS rebinding、重定向到内网和 IPv6 绕过具有测试覆盖。

### S3：租户资源治理与水平扩展

**目标：** 在多 Worker 和多租户场景下提供公平调度与预算控制。

任务：

- tenant/App 级 semaphore 和队列配额。
- 并发、token、CPU 时间、存储和网络预算。
- Worker/sandbox 节点能力注册、心跳与调度。
- task lease、超时回收、Worker crash 恢复与幂等持久化。
- 使用量统计、账单与告警接口。

验收：

- 单个 tenant 无法耗尽全局 Worker 并发。
- Worker 崩溃后 lease 可回收，任务状态可解释。
- 超预算请求产生稳定错误契约和审计记录。

### S4：高安全运行时

**目标：** 为不可信代码和高敏感租户提供更强隔离。

候选实现：

- gVisor/Kata Containers。
- Firecracker microVM。
- 专用 sandbox service / remote execution platform。
- 每 tenant 独立节点池和 KMS identity。

是否进入本阶段由风险等级、部署环境、成本和性能测试决定。

---

## 6. 架构演进方向

目标边界：

```text
AgentWorker
  → SandboxRunner（平台拥有的端口）
      ├── LocalSubprocessRunner（仅本地开发）
      ├── DockerSandboxRunner（自托管默认）
      └── RemoteSandboxRunner（托管/高安全）
```

`SandboxRunner` 应只暴露最小接口：

```python
class SandboxRunner(Protocol):
    async def execute(
        self,
        *,
        task_id: str,
        workspace: WorkspaceMount,
        command: AgentCommand,
        env: RuntimeEnvironment,
        policy: SandboxPolicy,
    ) -> AsyncIterator[AgentEvent]: ...

    async def terminate(self, task_id: str) -> None: ...
```

业务规则和租户校验继续留在 AgentWorker/use case 内；Docker/Kubernetes/microVM 细节位于外层 adapter。

---

## 7. 配置需求

建议新增配置：

| 配置 | 默认 | 说明 |
|---|---:|---|
| `AGENT_SANDBOX_BACKEND` | `local`（dev）/ `docker`（prod） | 沙箱实现 |
| `AGENT_WORKSPACE_ROOT` | `/data/workspaces` | workspace 根目录 |
| `AGENT_SANDBOX_MEMORY_MB` | `1024` | 单任务内存限制 |
| `AGENT_SANDBOX_CPUS` | `1.0` | 单任务 CPU 限制 |
| `AGENT_SANDBOX_PIDS_LIMIT` | `128` | 单任务进程限制 |
| `AGENT_SANDBOX_TIMEOUT_SECONDS` | `300` | 单任务执行超时 |
| `AGENT_WORKSPACE_QUOTA_MB` | `1024` | 单 App workspace 容量 |
| `AGENT_EGRESS_POLICY` | `deny-by-default` | 网络默认策略 |
| `AGENT_EGRESS_PROXY_URL` | — | 统一出口代理 |

生产环境若配置 `AGENT_SANDBOX_BACKEND=local`，启动预检应告警或拒绝启动。

---

## 8. 测试与验收矩阵

### 单元测试

- workspace UUID、canonical path、symlink escape。
- env allowlist 和 secret redaction。
- tool policy 求交集与审批复核。
- tenant/App budget 与错误契约。

### 集成测试

- App A 尝试读取 App B 文件。
- sandbox 尝试读取 API 源码、宿主机敏感路径、Docker socket。
- subprocess fork bomb、内存超限、磁盘超限和超时。
- stop signal、Worker shutdown 与 crash recovery。
- session resume 跨 sandbox 实例恢复。
- egress allow/deny、redirect、DNS rebinding、IPv4/IPv6 SSRF。

### 安全审查

- tenant boundary review。
- Agent runtime security review。
- 容器镜像与供应链扫描。
- seccomp/capability/rootless 配置验证。
- 凭证生命周期和日志脱敏验证。

---

## 9. 优先级与里程碑

| 优先级 | 事项 | 阶段 |
|---|---|---|
| P0 | subprocess 最小环境变量 allowlist | S0 |
| P0 | canonical path + symlink escape 防护 | S0 |
| P0 | Worker 端高风险工具审批复核 | S0 |
| P0 | 每任务容器只挂载当前 App workspace | S1 |
| P0 | 非 root、只读 rootfs、capability drop、资源限制 | S1 |
| P1 | workspace quota | S0/S1 |
| P1 | 网络 deny-by-default 与 egress proxy | S2 |
| P1 | tenant/App 并发与预算 | S3 |
| P2 | gVisor/Kata/microVM | S4 |

进入 S1 前必须先完成威胁建模、SandboxRunner 接口设计和 Docker 自托管部署压测。

---

## 10. 待决策问题

1. 自托管默认是否强制 Docker sandbox，还是允许显式接受风险后使用 local subprocess？
2. sandbox 是每消息一个实例，还是一个 session 保持一个实例？
3. session resume 只依赖 Anthropic session ID，还是还需保存 sandbox filesystem snapshot？
4. workspace 共享粒度是 App、Conversation 还是 Session？
5. 网络策略由平台、tenant、App 还是工具提供者管理，冲突时如何求交集？
6. 哪些工具属于高风险并强制人工确认？
7. Provider credential 如何以短生命周期形式注入 sandbox？
8. 自托管环境无法使用 rootless/container runtime 时的降级策略是什么？
9. 需要支持哪些操作系统和 CPU 架构？
10. S4 的触发标准是租户安全等级、代码执行能力还是合规要求？

---

## 11. 下一步

1. 在 `01-需求池/` 建立 `agent-runtime-sandbox` 需求入口并确定优先级。
2. 产出威胁模型和 PRD，明确风险等级、用户故事与验收边界。
3. 产出 TRD 与 ADR，决定 SandboxRunner 接口、生命周期和默认 backend。
4. 对 S0/S1 设计执行安全压力测试。
5. 按 S0 → S1 → S2 顺序拆解任务，禁止直接跳到容器实现而缺少策略层和测试契约。
