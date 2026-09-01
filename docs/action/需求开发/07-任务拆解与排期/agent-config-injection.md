# Agent 配置注入 — 第一刀实现交接

> 状态: 已完成 | 日期: 2026-09-01 | 分支: `feat/agent-config-injection`
>
> 第一刀 L1/L2 注入 + 第二刀配置生效闭环（refresh_config）均已交付并测试通过（后端 297 + 前端 413）。推迟项（permission/HITL、E-3 发布、旧 Worker 链退役等）保持"明确推迟"，已拆为后续需求。实现中另修复三个 bug（见文末"实现补记"）。

## 关联文档

- 需求来源: [agent-config-injection](../01-需求池/agent-config-injection.md)
- 决策记录: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- 总体规划: [roadmap](../00-总体规划/roadmap.md)（第二期地基）

---

## 这次做了什么（一句话）

把容器化 Claude 运行时从"裸运行时"变成"真正作为这个 agent 运行"——**在 provision（建容器）时解析 `AgentSoulConfig` + 租户凭证，注入容器**，覆盖决策"第一刀"里**不破坏当前会话**的 L1/L2 结构化注入子集。

## 实现范围（本次真正落地）

对齐决策"第一刀边界"，剔除有硬耦合会破坏会话的部分后，本次做：

| 决策项 | 配置来源 | 注入落点 | 状态 |
|---|---|---|---|
| 1 prompt 追加式 | `prompt.system_prompt` | `build_options.system_prompt` = `{preset:claude_code, append:人设}` | ✅ |
| 2 model 只认 Anthropic | `model.model` | 容器 env `AGENT_RUNNER_MODEL` | ✅ |
| 3-管道 模型接线 | `model.model` | ensure→node→docker env | ✅ |
| 3a 凭证按租户注入 | 租户 provider 凭证 | 容器 env `ANTHROPIC_API_KEY`/`ANTHROPIC_BASE_URL`，替掉 node 级共享 key | ✅ |
| 6 工具白名单 | `sdk.allowed_tools` | `build_options.tools`/`allowed_tools`（空则回退全集） | ✅ |
| 8 max_turns | `sdk.max_turns`(默认200) | `build_options.max_turns` | ✅ |
| 9 effort | `sdk.effort`(默认high) | `build_options.effort` | ✅ |
| 15 env.variables | `env.variables` | 容器 env（保留名受保护，不能覆盖凭证/model） | ✅ |

## 注入链路（贯穿两个跨进程 HTTP 边界）

```
create_agent_app_instance_task（Celery worker）
  └ _make_node_ensure 闭包
      ├ _resolve_tenant_id(app_id)         ← 从可信 apps 行重建 tenant（不信 payload）
      ├ resolve_runtime_env(app_id,tenant) ← 解析 active snapshot config + 租户凭证
      │    └ config_injection.build_runtime_env  ← 纯函数：config→env dict（含 launch JSON）
      └ NodeAgentClient.ensure(app_id, runtime_env)   [HTTP →]
          └ node /ensure 路由 _read_runtime_env（读 body，容错空 body）
              └ ContainerManager.ensure(..., runtime_env)
                  └ DockerAppRuntime.ensure_instance(..., runtime_env)
                      └ _environment：provider_env(node级fallback) < runtime_env(per-agent) < platform_env(不可覆盖)
                          → 容器 env
                              └ agent_runner.build_app 读 env（model + AGENT_RUNNER_LAUNCH_CONFIG JSON）
                                  └ build_options（人设/工具/turns/effort 生效）
```

**关键设计**：SDK 启动参数（人设/工具/turns/effort）打包成一个 JSON env 变量 `AGENT_RUNNER_LAUNCH_CONFIG`，与 model/key/url 走同一条 env 链，容器内 `agent_runner.load_launch_config` 解析。整条链每层加 `runtime_env` 参数，默认 `{}`/`None` **向后兼容**，未配置的 app 行为不变。

## 明确推迟（有硬依赖，本次不做）

- **permission bypass 移除 + permission 菜单（决策 5）**：决策明写它与 HITL 强绑定。去掉 `bypassPermissions` 但没有 HITL 反向通道接住 `can_use_tool`，非 bypass 会话会**卡死**。故 `build_options` 保持现状 `permission_mode="bypassPermissions"`。
- **HITL 双向通道**（决策消息链路最重一块，架构级）、**工具实时渲染/限流透出**、**L3 文件编辑器**（技能/CLAUDE.md/.mcp.json/附件）、**所有前端项**（模型调参隐藏、风险提示、permission 菜单 UI、文件编辑器 UI）。
- **旧全局 Worker 链退役**：`worker.py`/`adapter.py` 仍活跃（docker entrypoint.sh MODE=agent_worker 挂着），独立任务。

## 容错设计（配置注入是增强，不是新失败源）

- app 无 runnable config / 租户无凭证 → `resolve_runtime_env` 返回 `None` → 裸 ensure（第一期行为），provision 不崩。
- app 已删（tenant 解析不到）→ 裸 ensure。
- node `/ensure` 空 body / 坏 JSON → 无 per-agent env，不 500。
- **配置变更生效时机**：容器 env 随重建刷新；已存在容器复用旧配置。edit 改配置需 destroy+ensure 才生效（符合决策"session 不固定快照、容器随重建"）。

## 改动文件

**新增**：
- `api/core/agent_sdk/config_injection.py` — 配置→env/launch 纯函数（领域核心）
- `api/tests/unit_tests/core/agent_sdk/test_config_injection.py`（12）
- `api/tests/unit_tests/core/agent_sdk/test_agent_runner_entrypoint.py`（4）

**修改**（源）：
- `claude_agent_sdk_runtime.py` — RuntimeLaunchRequest 加字段 + build_options 接配置 + 追加式 prompt
- `entrypoints/agent_runner.py` — load_launch_config + build_registry 应用 launch config
- `docker_app_runtime.py` — ensure_instance/_environment 接 runtime_env（三层 env 优先级）
- `container_manager.py` — ensure 透传 runtime_env
- `node/http_surface.py` — _ensure 从 body 读 runtime_env（_read_runtime_env）
- `node_agent_client.py` — ensure 把 runtime_env 放进 body
- `tasks/create_agent_app_instance_task.py` — _load_agent_config/_resolve_credentials/resolve_runtime_env/_make_node_ensure

## 验证结果

- **后端单测 248 全绿**（新增 33 项 TDD，全程 RED→GREEN）
- **ruff lint** 改动文件全过
- **类型检查** 零新增错误（2 个既有 protocol 宽松 ERROR 在 main 原版就存在，非本次引入）
- **未做**：真实浏览器/容器 E2E（需启中间件+node+Anthropic 凭证），本次纯自动化验证。

## 明天验收建议

1. 看链路是否符合预期：`config_injection.py` 纯函数 + `create_agent_app_instance_task.py` 的 `resolve_runtime_env`/`_make_node_ensure`。
2. 跑 `uv run --project api python -m pytest api/tests/unit_tests/core/agent_sdk/ api/tests/unit_tests/tasks/test_create_agent_app_instance_task.py`。
3. 若要真机验证：需 destroy 掉已有容器让其重建（配置才注入），发一条 preview 消息看 agent 是否带人设/按配置模型跑。
4. 决策去留：permission bypass 是否按计划推迟到 HITL 一起做。

---

# 第二刀：接配置端到端生效闭环（2026-08-31 追加）

> 状态: 已完成 | 触发: 用户明确"接配置=界面改的配置能真正生效"，端到端完整闭环

## 背景：为什么第一刀还不算"接配置"

第一刀只做了**冷启动注入**——容器第一次建时读配置。但编辑者在界面**改配置后**：`save_composer` 存了新 snapshot、翻转了 `active_config_snapshot_id`（[agent_roster_service.py:187](../../../api/services/agent_roster_service.py)），**但没有任何一步让容器重建**。复用的容器保留旧 env（[container_manager.py](../../../api/core/agent_sdk/node/container_manager.py) 注释自证），preview 发消息的 `_load_bound_agent`（[agent_app_service.py:249](../../../api/services/agent_app_service.py)）只校验配置可运行、不重建。

**断点 = 环节 3**：界面改配置 → snapshot 更新 ✅ → 容器不重建 ❌ → 跑的还是旧配置。第一刀交接文档第 63 行把这记为"已知行为"，但没做自动化——用户要的"接配置"正是补上这一环。

## 这一刀做什么

| 编号 | 功能 | 验收 |
|---|---|---|
| R-1 | instance service 加 `refresh_config`：destroy 现容器 + re-ensure（用新 snapshot 解析的 env 重建），**保留 DB instance 行** | 已 ready 的 app 调用后容器被替换为带新 env 的实例；无 instance 的 app 是 no-op |
| R-2 | 异步 task `refresh_agent_app_instance_config_task`（Celery, queue=`agent_app`），tenant 从 app_id 重新解析 | 触发后后台重建，失败不连累保存；app 已删则跳过 |
| R-3 | `save_composer` 成功且产生新版本后 `.delay(app_id)` | 保存立即返回；no-op 保存（配置未变）不触发重建 |
| F-1（前端） | `sdk.allowed_tools` 工具白名单入口（Advanced 折叠区） | 见前端 TRD F-1 |
| F-2（前端） | 隐藏采样参数入口（配了不生效） | 见前端 TRD F-2 |

## 为什么异步（不同步 destroy+ensure）

`save_composer` 在 Console 的 gevent 同步 controller 路径；destroy+ensure 是跨进程 node I/O（慢、可能失败）。同步调 = 拖慢保存 + node 失败连累保存失败。复用第一刀已验证的异步模式（`create_agent_app_instance_task`）：保存只管写 DB + 发 Celery 信号，重建在 worker 后台，`create_instance` 幂等、重建失败仅让该 app instance 转 unavailable，不影响已保存的 snapshot。

## TDD 分步（RED → GREEN，后端）

### R-1｜`AgentAppInstanceService.refresh_config`
**RED** `test_agent_app_instance_service.py` 加：
- 已 ready instance → `refresh_config(app_id=...)` → 断言先 destroy（node destroy 被调）再 re-ensure（node_ensure 被调），DB 行仍在（未删）、generation 递增或保持可服务态。
- 无 instance → no-op（不调 node、不抛）。
- node 重建失败 → instance 转 unavailable（复用 `_ensure_node_and_finalize` 的失败语义）。
**GREEN** 加 `refresh_config`：`get_instance` → 有则经注入了 destroy 能力的路径 destroy 容器 + `_ensure_node_and_finalize` 重建（node_ensure 闭包已带 config 解析，天然读新 snapshot）。需给 service 注入 `node_destroy` 闭包（对称 `node_ensure`）。

> **关键**：`refresh_config` **不新解析配置**——它只 destroy + 调既有 `node_ensure` 闭包，而该闭包内部 `resolve_runtime_env` 每次都读**当前** active snapshot（第一刀已实现）。所以重建自动拿到新配置，无需 refresh 自己碰 config。职责干净。

### R-2｜`refresh_agent_app_instance_config_task`
**RED** `test_refresh_agent_app_instance_config_task.py`：
- 正常 → 调 `service.refresh_config(app_id=...)`；tenant 从 app_id 解析。
- app 已删（tenant 解析不到）→ 跳过，不抛。
- 无 online node / 重建失败 → 吞（不 retry 风暴），日志记。
**GREEN** 仿 `create_agent_app_instance_task` 写 task：`build_provisioning_instance_service()`（已带 node_ensure）+ 新增注入 node_destroy → `refresh_config`。

### R-3｜`save_composer` 触发
**RED** `roster` service/controller 测试：
- 配置**变化**的保存 → `refresh_agent_app_instance_config_task.delay(app_id)` 被调（app_id 由 agent→app owner chain 解析）。
- **no-op 保存**（`current.config_snapshot_dict == config.model_dump()`，:169 早返回）→ **不** delay。
**GREEN** `save_composer` 在 commit 成功且非 no-op 后，解析 agent→app_id，`.delay(app_id)`。owner chain：agent_id → 绑定的 app。**注意**：`save_composer` 现在不知道 app_id，需加解析（agent→app 绑定关系），或在 controller 层解析后触发。倾向 controller 层触发（service 保持纯 DB、不引 Celery 依赖，符合 PoEAA thin controller 之外的"编排副作用在边界"）。**实现时定**：controller 拿到 `save_composer` 返回（含是否新版本）后触发。

## 明确不做（这一刀边界）

- permission bypass / HITL（仍推迟，同第一刀）。
- 前端 F-3 开场白归位（评估后不做，见前端 TRD）。
- 不改 `create_instance` 的冷启动语义；`refresh_config` 是独立的"应用新配置"动作。
- 不做 fingerprint 智能判断（后端 TRD 设计一提过）——第二刀直接 destroy+rebuild，简单可靠；fingerprint 优化留后续（避免"配置没变也重建"的浪费，但 no-op 保存已在 R-3 挡掉大部分）。

## 依赖顺序

R-1（service 方法）→ R-2（task 包装）→ R-3（触发）；前端 F-1/F-2 独立可并行。

---

# 实现补记（2026-09-01 收尾）

## 最终验证
- 后端 297 测试通过，前端 413 测试通过，tsc 零新增错误。
- 完成真实浏览器 + 容器 E2E：改配置保存 → 容器按新配置重建、宿主持久化目录（session/workspace）保留；工具白名单 UI 勾选 → 生效并持久化；模型/endpoint 注入容器 env 生效。

## 提交（分支 `feat/agent-config-injection`，未合 main）
1. `feat: inject agent config into container runtime` — 配置注入链 + `/recreate` 端点
2. `feat: add tool whitelist to agent composer` — F-1 白名单 + 23 locale i18n + F-2
3. `fix: keep composer draft and refresh session list on save` — 下述 bug 1、3
4. `docs: agent config injection requirements and follow-up specs`

## 实现中发现并修复的三个 bug（均既有问题，非本期新引入，但阻塞交付故一并修）
1. **composerSessionKey 竞态**：`activeVersionId`（每次保存产生新 snapshot id）进了 Composer 的 React key，导致每次保存重挂组件、草稿被重置。修复：key 移除 activeVersionId，抽 `buildComposerSessionKey` 纯函数并加单测。
2. **配置保存误删持久化数据（P0）**：refresh 重建容器误用了"删应用"的 `/destroy`（含 `shutil.rmtree`），把 session transcript/workspace 一起删了。修复：新增 Node `/recreate` 端点（只删容器、保留 bind-mount 数据目录），refresh 走它；`/destroy` 留给真删应用；`node_destroy`→`node_recreate` 全链改名。
3. **新建会话后 session 列表不刷新**：列表拉取 effect 只在挂载/换 agent 时触发；改为在一轮对话完成（isRunning true→false）后刷新，此时后端已列出新会话（activeSessionId 变化触发过早，撞后端最终一致性）。

## 仍未做（明确留给后续需求）
permission 菜单 + HITL 双向通道、M-2 限流透出、E-3 发布数据层、C-4 provider 配置期校验、contracts 生成体系修复、旧全局 Worker 链退役。见需求池对应条目。
