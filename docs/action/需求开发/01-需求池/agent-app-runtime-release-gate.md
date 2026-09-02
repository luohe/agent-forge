# App 容器运行时发布门禁（目标环境真实 E2E）

> 状态: 草稿 | 优先级: P1 | 日期: 2026-09-02

## 一句话

在具备 Docker App 节点 + 真实 Claude 端点的目标环境上，执行 claude-agent-sdk-client-migration 的真实发布门禁（浏览器 ↔ Console API ↔ Node Agent ↔ Runner 三段 SSE 全绿 + 容器规格 + 双 App / 节点不可用场景），补齐主体迁移在本地无法完成的最后一道验收。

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
| 发布门禁 E2E | `E2E_START_AGENT_BACKEND=1` 三段 SSE + 容器规格断言 + 双 App / 节点不可用场景，全绿 | Task 14 |
| storage-opt 配额 | App 容器镜像依赖 overlay2 + xfs pquota，目标环境需核对存储驱动支持 | Task 7 遗留 |
| 节点不可用 E2E | `the bound App node is unavailable` step 需目标环境节点下线钩子（停 node agent / Redis 标记 offline），当前显式抛错而非 skip | Task 14 |

> 已在主体核实为**非本项遗留、勿混入**：后端 `build_node_client()` 已接线（commit `9667a4ed`，非 NotImplementedError）；前端 consoleClient 迁移属 [contracts-regeneration-fix](./contracts-regeneration-fix.md)。

## 边界与依赖

- **纯环境/验收遗留，非代码缺口**：主体代码已就位并本地验证；本需求只负责在目标环境执行真实门禁，不含新功能开发。
- **卡住下游**：主体测试验收明确「Task 15（清理旧运行时）门禁 = 本门禁真实 E2E 全绿，未满足前不得执行」——即 [remove-legacy-agent-runtime](./remove-legacy-agent-runtime.md) 的执行以本门禁通过为前置。
- 目标环境需求：独立 App 节点主机（systemd 跑 `MODE=agent_node`）+ 真实 Claude 端点 + 控制面与 App 节点物理分离（G-10）。

## 验收标准（草稿）

- 真实发布门禁 E2E（三段 SSE、容器规格、双 App、节点不可用）在目标环境全绿并留存证据。
- storage-opt 配额在目标环境存储驱动上核实生效。
- 通过后解除 [remove-legacy-agent-runtime](./remove-legacy-agent-runtime.md) 的执行前置门禁。
