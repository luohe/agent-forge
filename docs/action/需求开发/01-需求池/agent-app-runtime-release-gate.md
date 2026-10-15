# App 容器运行时发布门禁（目标环境真实 E2E）

> 状态: 已废弃 | 优先级: P1 | 日期: 2026-10-14 | 口径: 不是产品需求。目标环境门禁改由缺陷 [agent-app-runtime-release-gate](../11-系统缺陷/agent-app-runtime-release-gate.md) 跟进

## 一句话

在具备 Docker App 节点 + 真实 Claude 端点的目标环境上，执行 claude-agent-sdk-client-migration 的真实发布门禁（浏览器以 `POST .../messages` 注入消息并接收 JSON ACK，以独立 `GET .../events` SSE 经 Console API ↔ Node Agent ↔ Runner 接收事件 + 容器规格 + 双 App / 节点不可用场景），补齐主体迁移在本地无法完成的最后一道验收。

## 背景（拆分来源）

`claude-agent-sdk-client-migration` 主体已交付并经本地浏览器 E2E 验证核心链路（见其测试验收文档）。但**真实发布门禁**因本机无目标节点环境（Docker App 节点 + 真实 Claude 端点未就绪）而 **⏳ 未执行**。按任务约定，环境不可用则发布门禁不得判定为完成——这块不是代码缺口，而是**环境依赖的验收遗留**，故从主体需求拆出独立承接，避免主体因这一环境依赖项长期无法收尾。

## 关联文档

- 拆分来源（主体迁移测试验收）: [claude-agent-sdk-client-migration 测试验收](../08-测试验收/claude-agent-sdk-client-migration.md)
- 主线规划: [claude-agent-sdk-client-migration-roadmap](../00-总体规划/claude-agent-sdk-client-migration-roadmap.md)
- 部署配置: [docker-deployment](../09-发布运维/docker-deployment.md)
- 架构: [app-runtime-architecture](../04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md)
- 前置依赖（旧链退役门禁）: [remove-legacy-agent-runtime](./remove-legacy-agent-runtime.md)
- 关联遗留（契约生成，前端 consoleClient 迁移前置）: [contracts-regeneration-fix](./contracts-regeneration-fix.md)

## 待执行清单（目标环境遗留，代码查实基线 2026-09-02）

| 项 | 内容 | 来源 |
|---|---|---|
| 发布门禁 E2E | `E2E_START_AGENT_BACKEND=1` 验证消息 POST ACK、独立 GET events SSE 的 Console→Node→Runner 链路 + 容器规格断言 + 双 App / 节点不可用场景，全绿 | Task 14 |
| storage-opt 配额 | App 容器镜像依赖 overlay2 + xfs pquota，目标环境需核对存储驱动支持 | Task 7 遗留 |
| 节点不可用 E2E | `the bound App node is unavailable` step 需目标环境节点下线钩子（停 node agent / Redis 标记 offline），当前显式抛错而非 skip | Task 14 |

> 已在主体核实为**非本项遗留、勿混入**：后端 `build_node_client()` 已接线（commit `9667a4ed`，非 NotImplementedError）；前端 consoleClient 迁移属 [contracts-regeneration-fix](./contracts-regeneration-fix.md)。

## 边界与依赖

- **纯环境/验收遗留，非代码缺口**：主体代码已就位并本地验证；本需求只负责在目标环境执行真实门禁，不含新功能开发。
- **历史依赖已被后续决策越过**：初版计划曾把本门禁设为旧运行时清理的前置条件；旧 Agent 专用 Worker、自管 CLI subprocess 与旧 Agent chat 端点后来已在提交 `8bca5a5f` 中删除。该删除事实不等于本门禁通过，本需求仍需在目标环境独立执行并留存证据。
- 目标环境需求：独立 App 节点主机（systemd 跑 `MODE=agent_node`）+ 真实 Claude 端点 + 控制面与 App 节点物理分离（G-10）。

## 验收标准（草稿）

- 真实发布门禁 E2E（三段 SSE、容器规格、双 App、节点不可用）在目标环境全绿并留存证据。
- storage-opt 配额在目标环境存储驱动上核实生效。
- 通过后将结果回填主体测试验收；旧运行时已经删除，不再把本门禁描述为其执行前置条件。

## 门禁四项判据（2026-09-03 与代码核对后确认）

执行命令：`E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-app-runtime"`

| 项 | 算过的判据 | 关键约束 |
|---|---|---|
| A1 消息与事件链 | `@agent-v2 and @preview-app-runtime` 3 个 scenario 全 PASS，无 undefined/skip/fail；消息 POST 返回 ACK，独立 GET events SSE 经 Console、Node、Runner 真实产生并传递。环境缺失时首个 Given 带补救提示失败、绝不静默 skip | feature 现覆盖：冷启动/多轮/Stop（中性保留文本）/restart 后清空/双 App 隔离。**不含刷新恢复历史**（见下方出入点 1） |
| A2 容器规格 | 路线甲：单元测试已覆盖 spec 构造正确；目标环境人工/脚本 `docker inspect` 对真实容器核对 7 项 + 留证。不要求自动化 E2E step | 7 项：非 root UID 1001 / 仅 workspace+claude 为 bind 挂载 / 非只读 rootfs / drop ALL caps / 无 docker.sock / storage-opt 生效 / Runner 绑 127.0.0.1。规格源：`api/core/agent_sdk/adapters/docker_app_runtime.py` |
| A3 storage-opt | **写满触发 ENOSPC**：进真容器写 >2G 必须被拦成 No space left；配额内正常；`docker info` 驱动 + mount pquota 选项 + ENOSPC 回显归档 | 阈值用生产默认 2G（`_DEFAULT_LAYER_SIZE`）。⚠️ 只看 inspect 参数被接受 ≠ 过——overlay2+xfs 未开 pquota 会静默不限流 |
| A4 节点不可用 | **停 node agent 进程** → 等心跳超时（~30s，ADR-5 三次未命中）→ 节点 offline → 后端回 409 → 前端显示 `Preview unavailable` + Retry + 输入禁用。前端提示态正确即认定 409 已传导 | `AGENT_NODE_OFFLINE_HOOK` 需目标环境接「停绑定节点 node agent 进程」入口（URL）；E2E 等待窗口须 ≥30s |

**总口径**：四项全达标 + 证据归档才算通过；任一项用「参数被接受 / step 抛错跳过 / 前端凑巧显示」糊弄，按「环境不可用不得判定完成」约定，不算过。

### 与代码核对发现的文档出入点（待处置，非本次执行范围）

1. **刷新恢复历史缺 feature 场景**：产品预期是「刷新页面 → 重连原 session → 恢复历史」，但 `preview-app-runtime.feature` 场景 1 结尾的 `restart` step 点的是「Restart preview」按钮 = 开新 session **清空**历史（`steps.ts:99-105` 注释「a fresh session clears history」）。二者是不同能力。刷新恢复历史当前门禁命令**覆盖不到**，需另开需求补 refresh scenario。
2. **Probe#1 / mid-turn 判定为过期噪声**：早期清单列的这两项在 feature/steps 里无对应 step，语义不明，已从判据清单删除。

## 执行状态（2026-09-03 本机探测）

> 状态：**环境未就绪，门禁待执行**。本机不具备目标环境，门禁未跑。

本机探测结果（实证需求「本机无目标节点环境」）：

| 前置项 | 本机状态 | 影响 |
|---|---|---|
| `E2E_START_AGENT_BACKEND` / `AGENT_BACKEND_BASE_URL` | 未设置 | 无真实 runtime 后端，首个 Given 失败 |
| `AGENT_NODE_OFFLINE_HOOK` | 未设置 | A4 scenario 必抛错 |
| Docker 存储驱动 | overlayfs（非 overlay2） | A3 xfs pquota 配额几乎必然不生效 |
| 控制面 api:5001 / web:3000 | 未启动（unreachable） | 浏览器 E2E 无从跑起 |
| Claude 端点（ANTHROPIC_*） | 已设置 | 唯一具备项 |

**结论**：四项前置三缺，存储驱动也非 A3 所需，本机强跑只会在首个 Given 红，且非「控制面与节点物理分离」的真实形态，结果不作数。按需求原意，待独立 App 节点主机（systemd 跑 `MODE=agent_node`）+ 真实 Claude 端点 + 控制面/节点物理分离（G-10）就绪后执行本门禁。
