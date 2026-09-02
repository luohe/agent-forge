# Agent SDK MVP — 测试验收

> 状态: 已废弃 | 日期: 2026-09-02
>
> **本文档属 agent-sdk-mvp 旧方案（Claude session 走数据库 + 全局 Worker + CLI subprocess），已于 2026-09-02 整族废弃归档。** 设计方向已被 app-runtime 容器化方案取代；但对应旧运行时代码（`api/core/agent_sdk/worker.py`、`adapter.py`、`event_translator.py` 等）仍部分存在于仓库且仍是主聊天链路，退役见活跃需求 [remove-legacy-agent-runtime](../../01-需求池/remove-legacy-agent-runtime.md)。取代方案见活跃目录 `04-架构设计/claude-agent-sdk-client-migration-app-runtime-architecture.md`，本族索引见 [README](./README.md)。
>
> （原状态行：状态: 进行中 | 日期: 2026-08-13）

## 关联文档

- PRD: [agent-sdk-mvp](./02-PRD-agent-sdk-mvp.md)
- TRD: [agent-sdk-mvp](./03-TRD-agent-sdk-mvp.md)
- 任务拆解: [agent-sdk-mvp](./07-agent-sdk-mvp.md)
- 接口契约: [agent-session-api](./05-agent-session-api.md)

## 自动化验证

| 验证项 | 命令 | 期望 | 本次结果 |
|---|---|---|---|
| Agent SDK core unit tests | `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk -v` | PASS | ✅ 已由合并后端命令覆盖 |
| Agent App service tests | `uv run --project api --dev pytest api/tests/unit_tests/services/test_agent_app_service.py api/tests/unit_tests/services/test_app_service_agent_creation.py -v` | PASS | ✅ 已由合并后端命令覆盖 |
| Agent API controller tests | `uv run --project api --dev pytest api/tests/unit_tests/controllers/console/test_agent_app_chat.py api/tests/unit_tests/controllers/service_api/test_agent_chat.py -v` | PASS | ✅ 已由合并后端命令覆盖 |
| Frontend create app tests | `pnpm --dir web test web/app/components/app/create-app-modal/__tests__/index.spec.tsx web/utils/app-redirection.spec.ts` | PASS | ❌ 未运行成功：本机 Node.js v16.20.2 低于 pnpm 要求 v18.12 |
| Backend lint/type smoke | `make lint && make type-check` | PASS | ⚠️ 分开执行：`make lint` PASS；`make type-check` FAIL |
| Frontend typecheck | `pnpm --dir web type-check` | PASS | ❌ 未运行成功：本机 Node.js v16.20.2 低于 pnpm 要求 v18.12 |

## 本次执行记录

| 时间 | 命令 | 结果 | 说明 |
|---|---|---|---|
| 2026-08-14 | `uv run --project api --dev pytest api/tests/unit_tests/core/agent_sdk api/tests/unit_tests/services/test_agent_app_service.py api/tests/unit_tests/services/test_app_service_agent_creation.py api/tests/unit_tests/controllers/console/test_agent_app_chat.py api/tests/unit_tests/controllers/service_api/test_agent_chat.py -v` | ✅ PASS | 61 passed, 3 warnings in 28.01s。覆盖 adapter、worker、event translator、credentials、workspace、Agent App service、Console/Service API controller。 |
| 2026-08-14 | `pnpm --dir web test web/app/components/app/create-app-modal/__tests__/index.spec.tsx web/utils/app-redirection.spec.ts` | ❌ BLOCKED | pnpm 报错：`This version of pnpm requires at least Node.js v18.12`；当前 Node.js 为 v16.20.2。未验证测试本身。 |
| 2026-08-14 | `make lint` | ✅ PASS | ruff 自动格式化了 10 个文件并修复 6 个 lint errors；因本任务不应修改产品代码，已还原这些自动格式化变更。response contract lint 与 import-linter 通过。 |
| 2026-08-14 | `make type-check` | ❌ FAIL | pyrefly/mypy 报多处类型错误。包含既有无关错误（如 `AppGenerateService.generate_more_like_this`、TriggerManager、knowledge_index 等）以及 Agent SDK typing 待收口项（如 BroadcastChannel Redis client wrapper、`stream_with_context` generator、`MessageAgentThought` kwargs、`TaskPayload.config_snapshot_id` 可空）。Task 11 已记录 type-check 失败属于既有无关 TS 错误；本次仅如实记录，不视为 smoke 通过。 |
| 2026-08-14 | `pnpm --dir web type-check` | ❌ BLOCKED | pnpm 报错：`This version of pnpm requires at least Node.js v18.12`；当前 Node.js 为 v16.20.2。未进入 TypeScript type-check。 |

## 手工 Smoke

> 本次未启动 API、Redis、DB、Agent Worker，也未配置 Anthropic 凭证执行端到端手工 smoke。以下清单状态均为“待手工验证”，不得视为已通过。

1. 待手工验证：设置 `ANTHROPIC_API_KEY` 或配置 Anthropic model provider credential。
2. 待手工验证：启动 API、Redis、DB、Agent Worker。
3. 待手工验证：在 Studio 创建空白 Agent App。
4. 待手工验证：确认跳转到 `/agents/{id}/configure`。
5. 待手工验证：发送消息 `创建 hello.txt，内容为 hello agent`。
6. 待手工验证：确认 SSE 依次出现 `message`、可选 `tool_call`/`tool_result`、`message_end`。
7. 待手工验证：刷新消息历史，确认 `Message.answer` 与 `message_agent_thoughts` 已持久化。
8. 待手工验证：对同一 conversation 连续发送第二条消息，确认 payload 使用 `resume_session_id`。
9. 待手工验证：发送长任务并调用 stop，确认 SSE 收到 `error(code=agent_stopped)`。
10. 待手工验证：使用另一个 tenant 的账号访问该 conversation，确认返回 403 或 404。

## 契约收口结论

| 契约项 | 结论 | 证据 |
|---|---|---|
| O-2 `tool_call.tool_input` wire shape | ⚠️ 单元级规范化已覆盖，真实 CLI fixture 待观察 | 后端单元测试 `test_normalize_tool_use_accepts_object_or_json_string_input`、`test_translate_tool_use_parses_json_string_input_to_object` 通过；接口契约按 SSE object 约定记录。但本次未运行真实 M1 CLI fixture observation，不能声明已由真实 CLI 输出验证。 |
| O-3 `metadata.retriever_resources` | MVP 固定为空数组 | 知识库工具不在 MVP 范围，后续阶段再定义真实字段。 |
| Session resume | ✅ 单元测试覆盖 | `test_execute_passes_resume_argument`、`test_send_message_uses_active_runtime_session_as_resume_id` 通过。 |
| Stop | ✅ 单元测试覆盖 | adapter terminate、worker stop、Console/Service stop route 非 UUID task_id 测试通过。 |
| 多租户 / scope 隔离 | ✅ 单元测试覆盖核心服务边界 | app/conversation/message owner scope、other app / other user 拒绝测试通过；完整跨 tenant 手工 smoke 未执行。 |

## 未完成验证与风险

- 前端测试与前端 type-check 受本机 Node.js v16.20.2 限制未运行成功；需要 Node.js >= 18.12 环境补跑。
- `make type-check` 仍失败；其中包含既有无关类型错误，也包含当前 Agent SDK typing 待收口项。不能声明 type-check 已通过。
- 完整端到端手工 smoke 未执行；不能声明真实 API + Redis + DB + Agent Worker + Claude CLI 链路已通过。
- O-2 尚未执行真实 M1 CLI fixture observation；当前只有单元测试证明 EventTranslator 对 object / JSON string 输入的规范化行为。
- Task 6 提到的聚合 app service 测试 collection 失败（既有 `services.agent` 缺失）本次未运行，仍以 ledger 记录为准。
