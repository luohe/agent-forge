# Agent Runtime 网络出口隔离与 workspace 配额加固

> 状态: 已完成 | 优先级: 中（对外开放前必做） | 日期: 2026-10-14 | 口径: 以容器方案验收（独立容器、网络与资源边界），不另做出口代理白名单

## 关联文档

- 需求来源（前身路线图，已废弃归档）: [agent-runtime-sandbox-roadmap](../99-归档/agent-runtime-sandbox-roadmap.md)
- 当前运行时架构: [app-runtime-architecture](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 相关需求（旧链退役后旧缺口消失）: [remove-legacy-agent-runtime](./remove-legacy-agent-runtime.md)
- 呼应"对外开放前必做": [agent-config-injection](./agent-config-injection.md)、[agent-edit-publish-frontend](./agent-edit-publish-frontend.md)

## 一句话

补齐 app-runtime 容器化方案仍缺失的两项运行时安全边界——**容器网络出口隔离**与 **workspace 目录真实配额**，使多租户 Agent 执行在网络与磁盘维度具备可验证边界。

## 背景（代码查实基线，2026-09-02）

原「Agent Runtime 应用级沙箱路线」规划的 OS 级隔离，其**文件系统 / 进程 / 最小环境 / 资源限制**目标已被 app-runtime 容器化天然实现（每 App 独立 Docker 容器、非 root、`cap_drop=ALL`、`no-new-privileges`、CPU/内存/PID 限制、只挂 workspace、禁挂 Docker socket、symlink 逃逸防护）。该路线图已废弃归档。

但经代码核实，两项安全缺口在当前 app-runtime 下**仍完全/基本未实现**，本需求承接：

### 缺口一：网络出口隔离（零实现，最高优先）

- App 容器使用 Docker 默认 bridge 网络，**全量出网**（`docker_app_runtime.py` 容器 spec 无 network / egress / dns 字段）。
- 无 SSRF 防护，容器内 Agent 可访问 localhost 管理端口、云 metadata（169.254.169.254）、内网保留地址。
- 无域名/IP allowlist，无出站审计。

### 缺口二：workspace 目录配额（空壳）

- `storage_opt` 只限制容器**写层**，不覆盖 bind-mount 的 `workspace/` 与 `claude/` 宿主持久目录。
- `local_file_store` 的 `maintenance` 是构造入参空壳，无目录大小 / 文件数 / inode 计算与上限。
- 一个 App 可通过 Bash / 文件写入写爆宿主机磁盘，影响同节点其他 App。

## 范围

### 做

- **网络出口**：容器默认 deny-by-default 或仅连 egress proxy；平台/tenant/App 级域名/IP allowlist；阻断 localhost/metadata/内网保留地址；出站请求审计（目标/工具/task/结果）。
- **workspace 配额**：单文件大小、workspace 总容量、文件数/inode 上限；覆盖 bind-mount 持久目录（非仅容器写层）；超限时可预测终止 + 结构化错误事件。

### 不做（本需求边界）

- 只读 rootfs / seccomp / AppArmor / per-task 硬超时（app-runtime 已主动权衡 `read_only:False` 让 Bash 装依赖；这几项如需可另立）。
- gVisor / Kata / Firecracker microVM（原 S4，按风险等级另行评估）。
- tenant 级 CPU/token/并发预算治理（原 S3，独立需求）。

## 依赖与边界

- **架构基线**：以 app-runtime（`AppRuntime`/`DockerAppRuntime`）为准，不沿用废弃路线图的 `SandboxRunner` 设计。
- **与 remove-legacy 的关系**：旧 worker+subprocess 链路（`os.environ.copy()`、弱路径校验）的安全缺口由 [remove-legacy-agent-runtime](./remove-legacy-agent-runtime.md) 退役后自动消失，不在本需求；本需求只针对新 app-runtime 容器。
- **时机**：标注"对外开放前必做"——内部 Preview / 单一使用者阶段风险可控，对外开放（多终端用户）前必须补齐，与 config-injection / edit-publish-frontend 的"对外开放前"清单一致。

## 待澄清问题（进入 PRD 前）

- egress proxy 复用 Dify 现有 ssrf_proxy（`docker/ssrf_proxy/`）还是新建？
- 网络策略粒度：平台 / tenant / App / 工具，冲突时如何求交集？
- workspace 配额用文件系统 quota（xfs pquota）还是应用层计量？与 release-gate 的 storage-opt 核实如何协同？
- MCP / 自定义 API 工具的出站（容器回调 Dify 后端）如何与 deny-by-default 协调（见 agent-tool-bridge 系列）？
