# 换模型端点后旧 session 失效处理

> 状态: 已完成 | 日期: 2026-09-01 | 核对: 2026-09-03
>
> 核对代码后确认：本需求的核心——"换端点触发容器重建后旧 session 无法延续"——已由既有实现闭环（见下方「核对结论」）。原退出条件第二条中"换错端点导致发消息连不通"属于另一类问题（配置错误的运行期反馈，非 session 失效），已拆为独立需求 [agent-endpoint-change-error-feedback](./agent-endpoint-change-error-feedback.md)。

## 核对结论（2026-09-03）

需求背景（下方第「背景」节第 3 点）称"容器重建后旧 session 运行时上下文无法延续"——此前提**已被既有代码推翻**，会话失效链路已闭环：

| 环节 | 代码位置 | 行为 |
|---|---|---|
| 配置变更触发重建 | `api/services/agent_app_instance_service.py` `refresh_config` | 走 `node_recreate` 而非 delete |
| 重建**保留** transcript | `api/core/agent_sdk/node/http_surface.py` `_recreate` | 只拆容器，保留宿主 bind-mount data dir（注释明确禁止走 `/destroy`，否则 transcript 丢失）|
| 重开 session 自动续接 | `api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py` `_resolve_create_or_resume` | 探测本地 transcript，存在则 `resume` 而非 create |

旁证：[agent-config-injection 测试验收](../08-测试验收/agent-config-injection.md) 第 29 行 P0 回归——改配置重建后 transcript + workspace 完整保留。resume/recreate 引入于 commit `46bc4ad8`(2026-08-30) 与 `c423f095`(2026-09-01)。

> 使用前仍需结合当时代码验证：以上位置为 2026-09-03 核对时的事实，后续演进可能变化。

## 关联文档

- 拆分来源: [agent-config-injection](./agent-config-injection.md)（E2E 验证时用户实测发现）
- 拆出需求（2026-09-03）: [agent-endpoint-change-error-feedback](./agent-endpoint-change-error-feedback.md)（换错端点/凭证导致运行期连不通的错误反馈，本需求未覆盖）
- 相关需求: [agent-preview-session-list-refresh](./agent-preview-session-list-refresh.md)、[agent-preview-session-resume](./agent-preview-session-resume.md)
- 相关决策: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)（config 注入触发容器重建 + session 持久化缺口）

---

## 一句话

编辑者更换模型端点（`ANTHROPIC_BASE_URL` / 自定义 anthropic_api_url）并保存后，该 agent 之前的运行时 session 变得无法继续使用（发消息异常/接不上上下文），需要对"配置变更导致 session 失效"给出明确的产品与技术处理。

## 优先级

**P1**——影响正在调试的编辑者：换端点是常见操作，换完旧会话静默失效，体验割裂、易误判为系统故障。

## 背景（实证，2026-09-01）

- 端点走 `ANTHROPIC_BASE_URL`，经 `config_injection.build_runtime_env`（`api/core/agent_sdk/config_injection.py:93`）注入容器 env。
- 端点变更属于配置变更 → 保存触发 `refresh_config`（`agent_app_instance_service.py`）→ **destroy 旧容器 + 新建容器**。
- session transcript 依赖容器内目录（`session_store=None`，resume 读本地 `claude/` transcript，`claude_agent_sdk_runtime.py:14`）。容器重建后，旧 session 的运行时上下文无法延续。
- 叠加已知缺口：session 尚未做外部持久化（第二期 session 持久化工作），"配置变更→重建容器→session 断"这条链目前无兜底。

即：换端点（或任意进入容器 env 的配置）保存 → 容器重建 → 旧 session 失效。用户实测"换了模型端点后发消息不回复/旧会话不可用"即此。

## 范围

### 做

- **明确产品行为**：配置（尤其端点/模型/凭证等进 env、必然触发容器重建的项）变更后，对进行中的 session 采取一致、可预期的处理。候选方向（TRD 阶段定）：
  - 变更保存时**显式提示**"配置已更新，当前会话将基于新配置开始新会话"（already 有类似"开始新会话"交互，需覆盖端点变更场景，避免静默失效）。
  - 或：换端点后**自动开新会话**并禁用/归档旧会话入口，不让用户在失效会话上继续发消息。
- **区分"需重建"与"不需重建"的配置变更**：并非所有保存都该重建容器/废会话——评估端点/模型/凭证（进 env，必重建）vs 提示词/白名单（launch 参数，是否也必须重建？）的分类，减少不必要的会话失效。
- 与 **session 持久化**协同：若 session 能持久化到外部（session_store），部分场景可跨容器重建续接，缩小"失效"范围。

### 不做（本需求边界）

- 不在此需求内完整实现 session 外部持久化（那是独立的第二期 session 持久化工作，本需求只对接其边界）。
- 不改变"端点/凭证进 env 必须重建容器"的既有架构（除非分类评估另有结论）。

## 退出条件

- 换模型端点（及同类进-env 配置）保存后，用户**不会**在一个静默失效的会话上继续发消息；行为明确（提示 + 开新会话，或自动切换）。
- 若旧会话确定不可续，UI 明确标示，不出现"发消息无响应"的无反馈状态。

## 待核实项（启动时回查）

- 端点变更是否**一定**触发容器重建，还是可通过运行时热更新 env 避免（当前注释称容器保持启动时 env，改配置必重建——需确认无热更通道）。
- 提示词/白名单等 launch-config 类变更是否也触发重建（若否，则只有 env 类变更需废会话，范围更小）。
- 与 session 持久化需求的依赖边界：哪些失效场景可由持久化续接、哪些必须开新会话。
- 用户实测的"发消息不回复"是否伴随后端报错（换端点后新容器凭证/端点是否配通）——需与"会话失效"区分，避免混淆两类问题。
