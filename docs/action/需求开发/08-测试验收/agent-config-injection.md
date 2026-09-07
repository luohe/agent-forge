# Agent 配置注入 — 测试验收

> 状态: 已完成（功能范围；目标环境发布门禁未执行） | 日期: 2026-09-07

## 关联文档

- 需求来源: [agent-config-injection](../01-需求池/agent-config-injection.md)
- PRD: [agent-config-injection](../02-PRD/agent-config-injection.md)
- 后端 TRD: [agent-config-injection-backend](../03-TRD/agent-config-injection-backend.md)
- 前端 TRD: [agent-config-injection-frontend](../03-TRD/agent-config-injection-frontend.md)
- 任务拆解（含实现补记）: [agent-config-injection](../07-任务拆解与排期/agent-config-injection.md)
- 目标环境发布门禁: [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md)

---

## 当前结论

必须分别理解以下三层状态：

| 层次 | 当前状态 | 口径 |
|---|---|---|
| 功能实现 | 已完成 | 第一刀 L1/L2 配置注入及第二刀配置保存后重建生效闭环已进入当前代码；工具白名单、模型、凭证、endpoint、prompt、max turns、effort 与受控环境变量均有对应实现。 |
| 本地核心验证 | 有历史通过证据 | 2026-09-01 的实现分支曾完成相关自动化测试和本机浏览器 + 容器 E2E；这些数字仅代表当时提交附近的历史证据，不代表 2026-09-07 当前工作树。 |
| 目标环境发布门禁 | 未执行 / 未通过 | 未在生产级目标环境完成三段链路、容器规格、storage-opt 配额和节点不可用场景门禁；不得以“功能已完成”推导为“可发布”。 |

本轮仅核对代码、需求状态和历史记录并修订文档，**未运行任何测试或 E2E**。

## 当前功能边界

### 已实现

- 保存配置后通过异步 refresh/recreate 使容器按新配置重建，同时保留 session transcript 与 workspace。
- 配置经 snapshot 和 runtime env 注入 Runner，包含模型、租户级凭证、endpoint、追加式 system prompt、工具白名单、max turns、effort 和受保护的自定义环境变量。
- 工具白名单 UI、保存期间 Composer 草稿保持、会话列表在一轮结束后刷新。

### 独立需求，不属于本需求“已完成”范围

- permission 非 bypass 与 HITL 双向通道：仍为独立草稿需求 [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)，当前运行时仍保持 `bypassPermissions`。
- Publish 数据层 E-3 与 provider 配置期校验 C-4：仍为独立草稿需求 [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md)；“保存配置生效”不等于“发布已接通”。
- 目标环境发布门禁：由 [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md) 承接，当前状态为草稿且待执行。
- contracts 生成与前端 `consoleClient` 迁移：由 [contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md) 独立承接。

## 历史验证证据

> 以下均为历史记录，不是本轮测试结果，也不证明当前含未提交改动的工作树仍然全绿。

| 日期 | 证据基线 | 历史记录 |
|---|---|---|
| 2026-09-01 | 实现提交 `c423f095`、`f58cb49e`、`ac0bc695`；验收记录提交 `0ea09a84` | 后端相关测试 **297 passed**；前端相关测试 **413 passed**；`tsc --noEmit` 记录为零新增错误（另有 9 项既有错误）。 |
| 2026-09-01 | `0ea09a84` 及任务拆解中的实现补记 | 本机浏览器 + 容器 E2E 曾验证：配置保存后容器重建并注入新环境、工具白名单持久化并生效、持久化目录保留、Composer 草稿不丢、会话列表刷新。 |

历史证据未包含生产级目标环境 release gate，且不能替代针对当前工作树重新执行测试。

## 发布门禁状态

目标环境门禁目前仍为**待执行**，至少包括：

1. 浏览器 ↔ Console API ↔ Node Agent ↔ Runner 的真实链路验收；
2. 容器安全规格核对；
3. overlay2 + xfs pquota 下的 storage-opt 写满验证；
4. 节点不可用后的 409 与前端错误态。

门禁执行口径和环境探测见 [agent-app-runtime-release-gate](../01-需求池/agent-app-runtime-release-gate.md)。四项未全部通过并归档证据前，不得标记为“发布完成”或“目标环境验收通过”。

## 部署注意

删除 node 级共享 key 属行为变更，凭证改为按租户、按 App 注入。目标环境发布前仍需确认租户已配置 Anthropic 凭证；否则容器可能走无 per-agent 凭证的裸 ensure。该事项尚无本轮目标环境验证证据。
