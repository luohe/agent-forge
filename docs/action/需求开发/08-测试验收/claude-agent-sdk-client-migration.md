# Claude Agent SDK Client 迁移（App 容器运行时）— 测试验收

> 状态: 进行中（功能主体已实现；目标环境发布门禁未执行） | 日期: 2026-09-07

## 关联文档

- 任务拆解: [claude-agent-sdk-client-migration](../07-任务拆解与排期/claude-agent-sdk-client-migration.md)
- 迁移规划: [claude-agent-sdk-client-migration-roadmap](../00-总体规划/claude-agent-sdk-client-migration-roadmap.md)
- 目标环境发布门禁: [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md)
- 旧链退役: [remove-legacy-agent-runtime](../01-需求池/remove-legacy-agent-runtime.md)

## 当前结论

必须分别理解以下三层状态：

| 层次 | 当前状态 | 口径 |
|---|---|---|
| 功能实现 | 主体已实现 | Preview 已使用 Console API → Node Agent → App 容器 Runner → Claude Agent SDK；每 App 一个容器和本地文件空间，每 Session 一个 SDK Client。 |
| 本地核心验证 | 有历史通过证据 | 2026-08-30 的历史记录称本机真实浏览器 + 容器链路曾覆盖冷启动、多轮、Stop、刷新恢复、session resume 和删除回收；它不代表 2026-09-07 当前工作树。 |
| 目标环境发布门禁 | 未执行 / 未通过 | 三段链路、容器规格、storage-opt 配额、节点不可用场景尚未在目标环境完成门禁；迁移整体不得无条件标为“已完成”或“可发布”。 |

本轮仅核对代码、需求状态和历史记录并修订文档，**未运行任何测试、E2E 或 release gate**。

## 当前功能与消息链路

- Preview 使用 app-runtime 新链：Console API 根据可信绑定定位 Node Agent，Node Agent 转发到 App 容器内 Runner，Runner 使用官方 `claude-agent-sdk==0.2.152`（bundled Claude Code runtime 2.1.259）。Python `mcp` 依赖仍为 1.29.0，本次升级不表示已采用 MCP2。
- 当前消息交互是分离模型：发送消息使用 **POST 并先返回 ACK**，事件消费使用独立的 **GET events 流**；不能继续描述成 POST 请求自身持续承载全部 SSE 输出。
- Session transcript 与 workspace 位于 App 节点的持久目录；PG 保存运行时 session 的权限/状态索引，而不是完整 transcript。
- 新链不再依赖早期方案中的 Dify Session Store、Redis per-session input/event streams、owner generation 或全局 asyncio Agent Worker。
- 当前投影按 Anthropic `message.id` 聚合 assistant 片段，不承诺“一用户回合一条 assistant”；tool-only assistant row 可以存在，`created_at` 当前固定为 `0`。
- 当前 `sequence` 只在单个 SessionActor live epoch 内递增，Actor 重建后可从 0 开始；它不是 replay cursor。
- SDK 0.2.140 起新增 `ResultError`；验收必须覆盖其安全错误映射，并证明 SDK 先 yield `ResultMessage` 后再抛 `ResultError` 时同一失败只产生一个 terminal。

## 旧链当前状态

旧全局 Worker / Redis `agent_tasks` / 自管 Claude CLI subprocess 运行时代码已在 2026-09-03 的 `8bca5a5f` 删除，原三个旧 chat 端点同步下线。因此：

- “`worker.py` / `adapter.py` 仍存在且是主聊天链路”是历史状态，不能再作为当前事实；
- **代码删除已完成**不等于**主聊天已切到 app-runtime**：主聊天生产接入未在该删除任务中完成；
- 目标环境 release gate 也未因旧链代码删除而自动通过。

详细历史范围见 [旧链退役执行快照](../99-归档/remove-legacy-agent-runtime-execution.md)。

## 历史验证证据

> 以下数字和结论是带日期、commit 的历史证据，不是本轮测试结果，也不能证明当前含未提交改动的工作树仍然全绿。

### 2026-08-29 自动化记录

证据提交：`8ba79f04`（`test: gate preview app runtime release`）。当时文档记录：

| 验证项 | 历史结果 |
|---|---|
| compose 生成与默认/profile 配置解析 | PASS |
| profile 门控 | PASS |
| Cucumber dry-run | **3 scenarios / 42 steps** 全部绑定 |
| `api/docker/entrypoint.sh` shell 语法 | PASS |

该记录还明确：当时目标环境门禁未执行，且部分当时阻塞项后来已经解决或拆分，不能直接当作当前发布结论。

### 2026-08-30 本地核心链路记录

证据提交：`78731a90`（`docs: close out phase-1 migration acceptance status`）。当时记录本机真实浏览器 + 容器 E2E 覆盖：冷启动、多轮、Stop（保留中性文本）、刷新恢复、Runner 重启后的 session resume、删除后的容器/目录/DB/Redis 资源回收。

这是一条历史验收记录；本轮未重新执行，也不是生产级目标环境 release gate。

### 2026-09-03 旧链删除记录

实现提交：`8bca5a5f`（`refactor: 退役 agent-sdk-mvp 旧 Agent 运行时代码`）。其归档执行记录记载：旧链关键符号在活代码中 0 命中、相关单元测试 **205 passed**、新链入口可导入、compose config 与 `dev/ty-check` 通过。

这些同样是 2026-09-03 提交附近的历史证据，不代表当前工作树验证结果；且该任务明确未完成主聊天 app-runtime 接入和 release gate。

## 目标环境发布门禁

执行入口：

```bash
E2E_START_AGENT_BACKEND=1 pnpm -C e2e e2e -- --tags "@agent-v2 and @preview-app-runtime"
```

当前状态：**未执行 / 未通过**。门禁由 [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md) 独立承接，至少包含：

1. 目标环境真实三段链路场景全部通过，无 undefined、skip 或 fail；
2. 真实容器规格核对；
3. overlay2 + xfs pquota 下通过写满触发 ENOSPC 证明 storage-opt 生效；
4. 停止绑定 Node Agent 后，心跳超时、后端 409 和前端 unavailable 状态完整传导；
5. generation 在 recreate/refresh 前原子递增，旧代状态回写被拒绝；在该实现落地前，现有同代条件 UPDATE 不得作为完整 fencing 的通过证据；
6. 上传边界按当前事实验收：仅单文件、Console 与 Node 两跳整文件读入内存、无应用层大小上限；后续流式传输与大小/数量硬限制必须有独立测试后才能成为保障；
7. idle 回收按当前事实验收：Registry 只能识别空闲 Session，尚无周期 sweep；不得把“5 分钟自动断开”计为通过；
8. SSE 事件覆盖已实现的 `system`，并验证 `sequence` 在 Actor 重建后允许重置，不能充当持久续传游标。

四项全部达标并归档证据前，不得宣称迁移“发布完成”。现有需求记录还指出，当前 feature 对“刷新后恢复历史”的覆盖与“Restart preview 新开 session 清空历史”并非同一场景，release gate 执行时应按独立需求记录的现行判据处理，不能用后者代替前者。

## 独立后续需求

- 权限模式与 HITL 双向通道：[agent-permission-hitl](../01-需求池/agent-permission-hitl.md)，状态为草稿；不属于迁移主体已实现范围。SDK 0.2.140 起 string prompt 已支持 `can_use_tool`，但产品反向回答通道与审批 UI 尚未实现。其验收必须证明 `tools`（可见集合）、`allowed_tools`（自动批准子集）与 `disallowed_tools`（禁止集合）语义分离，且至少一个非自动批准的危险工具真实进入 `can_use_tool` callback。
- Publish 数据层与 provider 配置期校验：[agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md)，状态为草稿；Preview 可用不代表 Publish 已接通。
- 前端契约生成与 `consoleClient` 迁移：[contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md)。
- 主聊天接入 app-runtime：旧端点已随旧链删除而下线，但生产主聊天的新入口尚未在旧链删除任务中完成，需另行推进和验收。
