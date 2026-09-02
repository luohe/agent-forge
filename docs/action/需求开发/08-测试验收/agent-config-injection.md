# Agent 配置注入 — 测试验收

> 状态: 已完成 | 日期: 2026-09-01

## 关联文档

- 需求来源: [agent-config-injection](../01-需求池/agent-config-injection.md)
- PRD: [agent-config-injection](../02-PRD/agent-config-injection.md)
- 后端 TRD: [agent-config-injection-backend](../03-TRD/agent-config-injection-backend.md)
- 前端 TRD: [agent-config-injection-frontend](../03-TRD/agent-config-injection-frontend.md)
- 任务拆解（含实现补记）: [agent-config-injection](../07-任务拆解与排期/agent-config-injection.md)

---

## 验收结论

第一刀 L1/L2 配置注入 + 第二刀配置生效闭环已交付并验证通过。分支 `feat/agent-config-injection`（未合 main）。

## 自动化测试

- 后端：**297 通过**（`api/tests/unit_tests/core/agent_sdk`、services、tasks、controllers 相关）。含新增 config_injection、agent_runner_entrypoint、refresh_task、node http_surface recreate、node_agent_client recreate 等 TDD 用例。
- 前端：**413 通过**（`web/features/agent-v2/agent-detail/configure`、`agent-composer`）。含 conversions-sdk、sdk-tools、composer-session-key、session-list 等新用例。
- 类型检查：`tsc --noEmit` 零新增错误（既有 9 项与本次无关）。

## 真实浏览器 + 容器 E2E（本机）

- **配置注入生效**：改模型 / endpoint 保存 → 容器按新配置重建，容器 env 实测含 `AGENT_RUNNER_MODEL`、`ANTHROPIC_API_KEY`、`ANTHROPIC_BASE_URL`、`AGENT_RUNNER_LAUNCH_CONFIG`（人设/工具/turns/effort）。
- **工具白名单**：UI 勾选 → payload 写入 `sdk.allowed_tools` → 持久化到 snapshot → 注入容器；全勾归一为"全集"。
- **数据保护（P0 回归验证）**：改配置保存触发容器重建后，宿主 bind-mount 持久化目录（`claude/` session transcript + `workspace/`）**完整保留**（修复前会被 `shutil.rmtree` 误删）。
- **草稿不丢**：改配置保存后 Composer 草稿不再被重置（composerSessionKey 竞态已修）。
- **会话列表刷新**：一轮对话完成后新会话自动出现在列表。

## 未覆盖 / 遗留

- permission 非 bypass 运行、HITL 审批流：本期未做（`bypassPermissions` 保持），已拆 [agent-permission-hitl](../01-需求池/agent-permission-hitl.md)。
- 发布数据层 E-3、provider 配置期校验 C-4：已拆 [agent-publish-data-layer](../01-需求池/agent-publish-data-layer.md)。
- contracts 生成体系修复（前端暂用本地手写类型）：已拆 [contracts-regeneration-fix](../01-需求池/contracts-regeneration-fix.md)。
- 换端点后旧 session 失效的产品化处理：核对后确认会话失效链路已由 recreate（保留 transcript）+ resume 闭环，[agent-endpoint-change-session-invalidation](../01-需求池/agent-endpoint-change-session-invalidation.md) 已标记完成；剩余"换错端点/凭证运行期连不通的错误反馈"拆为 [agent-endpoint-change-error-feedback](../01-需求池/agent-endpoint-change-error-feedback.md)。

## 部署注意（记账）

- 后端 TRD 标注：删除 node 级共享 key 属行为变更，凭证改为按租户/按 app 注入；生产部署时需确认租户已配 Anthropic 凭证，否则容器走裸 ensure（无 per-agent 凭证）。本期本机验证，未做生产发布。
