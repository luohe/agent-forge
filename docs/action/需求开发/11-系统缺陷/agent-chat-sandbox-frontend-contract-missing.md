> 状态: 已修复 | 严重度: 中 | 日期: 2026-09-06（2026-11-06 更新）

# Agent 预览 chat+sandbox 前端线引用了后端未实现的接口/类型契约，前端 TypeScript 编译不过

前端 `agent-v2` 预览面板的一整条「chat 会话 + sandbox 工作目录 + build 草稿」功能线已经写好并提交，但它依赖的后端接口大多**尚未实现**，对应的 generated 契约（`@dify/contracts` + `consoleQuery`/`consoleClient`）因此无法生成。结果是这些前端文件引用不存在的契约成员，`vp check`（TypeScript 诊断）报大量 TS2339 / TS2305 / TS7006，整个 `preview/` 目录编译不过，pre-commit hook（`block-no-verify` 硬禁绕过）被卡。这是**前端先行、后端未跟上**的半成品状态，非单点 bug。

## 关联

- 发现于：整理提交本仓库工作区时（R-6 容器丢失自愈修复完成后），前端 preview 目录无法通过 pre-commit `vp check`。
- 相关缺陷：[agent-preview-session-event-stream](./agent-preview-session-event-stream.md)（R-1~R-6，同属 preview 会话线，但那批已修复且编译通过）、[agent-preview-todo-plan-surface](./agent-preview-todo-plan-surface.md)、[agent-preview-task-lifecycle-surface](./agent-preview-task-lifecycle-surface.md)（同属 preview 呈现线）。
- 契约生成链：`packages/contracts` 的 `gen-api-contract`（`api/dev/generate_swagger_specs.py` + `generate_fastopenapi_specs.py` → openapi spec → `openapi-ts`）。生成产物 `packages/contracts/generated/api/console/agent/types.gen.ts` 上次生成于 2026-09-03。
- 前端代码位置：`web/features/agent-v2/agent-detail/configure/components/preview/`（`chat-runtime.tsx` / `chat-session.tsx` / `chat-conversation.tsx` / `chat-history.ts` / `working-directory-panel.tsx` 及 `hook/use-working-directory-panel.tsx`），入口经 `composer-session.tsx` → `build-chat.tsx` / `preview-chat.tsx` / `right-panel-chat.tsx`。
- 后端现有 agent 路由：`api/controllers/console/agent/roster.py`（`/agent`、`/agent/{id}`、`/agent/{id}/composer`）、`preview_sessions.py`（preview 会话那套）。**仅此**。

## 现象（可复现）

在 `web/` 下对 preview 目录跑静态检查：

```
npx vp check features/agent-v2/agent-detail/configure/components/preview/
```

报 8+ 类 TypeScript 错误，典型：

- `TS2339 Property 'chatMessages' does not exist on ...`（`consoleQuery.agent.byAgentId.chatMessages`）
- `TS2339 Property 'sandbox' does not exist on ...`、`Property 'workflowRuns' does not exist on ...`
- `TS2305 Module '@dify/contracts/api/console/agent/types.gen' has no exported member 'AgentIconType' / 'SandboxListResponse' / 'SandboxReadResponse' / 'SandboxFileEntryResponse' / 'MessageDetailResponse' / 'AgentThought'`
- `TS7006 Parameter 'file' / 'thought' / 'feedback' implicitly has an 'any' type`（因上游类型缺失退化成 any）

这些文件是**活代码**（被 `composer-session` 顶层引用，非废弃），故不能靠删除解决；前端确实需要这些契约。

## 根因（已确认）

前端这条线引用的后端接口，**后端 agent 路由里根本不存在**，因此 `gen-api-contract` 无法把它们生成进契约：

**缺失的后端接口（前端 `consoleQuery`/`consoleClient` 引用，后端未实现）：**

| 前端引用路径 | 用途 |
|---|---|
| `agent.byAgentId.chatMessages(.get / .byTaskId.stop / .byMessageId.suggestedQuestions)` | 预览会话消息历史 / 停止 / 建议问题 |
| `agent.byAgentId.sandbox(.get / .files.get / .files.read / .files.upload)` | Agent 沙箱工作目录列举/读/传 |
| `agent.byAgentId.buildChat.finalize` / `agent.byAgentId.buildDraft(.get/.apply/.checkout/.delete)` | build 草稿会话 |
| `agent.byAgentId.apiAccess / apiEnable / apiKeys(.byApiKeyId)` | Agent API 访问与密钥 |
| `apps.byAppId.workflowRuns.byWorkflowRunId.agentNodes.byNodeId.sandbox.files(.read/.upload)` | workflow 运行内 agent 节点沙箱 |

**缺失的契约类型（`@dify/contracts/api/console/agent/types.gen`，后端无对应 schema）：**
`AgentIconType`、`AgentThought`、`MessageDetailResponse`、`SandboxListResponse`、`SandboxReadResponse`、`SandboxFileEntryResponse`。

**为什么重新生成也补不齐（已验证）：** 契约是从后端 openapi spec 生成的镜像；后端 agent 路由只有 roster（含 composer）+ preview_sessions，没有 chatMessages/sandbox/workflowRuns/build/apiKeys 接口，也没有上述 schema。跑 `gen-api-contract` 只能同步后端**已有**的接口，前端缺的这批**生成不出来**。因此这不是「契约过期未同步」的单点问题，而是「后端接口未实现」的功能缺口。

## 影响面

- **爆炸半径**：`web/features/agent-v2` 预览面板的 chat+sandbox+build 前端线；前端 `vp check` / typecheck 不通过。不影响后端、不影响已修复并编译通过的 R-1~R-6 会话事件流与自愈逻辑（那批只碰 `session-transport.ts` / `use-agent-session.ts`，本身干净）。
- **提交/CI**：这批前端曾以 `git commit -n`（绕过 hook）落地（提交 `7bd5129e`），因此**编译错已在主干代码里**；CI 若跑前端 typecheck 会红。
- 无多租户/安全/数据损坏面（纯类型/接口缺失，非运行时越权）。

## 处置

**已修复**（2026-11 分支 `chore/agent-post-refactor-cleanup`）。

前提变化：记录本 bug 后不久，agent-v2 详情页经历重构（VS Code 风格双栏工作台形态），原来的「chat 会话 + sandbox 工作目录 + build 草稿」前端线整体被新实现替换（preview 改为 `preview_sessions` 契约 + transcript 链路），文首所列的前端文件已随之删除或重写。当时的「活代码不能删」结论随之失效——悬空引用在重构清理批次中**连同载体代码一并删除**，而非单独摘除引用。

本次清理实际删除/修正：

- preview 线：chat-runtime / chat-session / chat-conversation / working-directory-panel / build-draft-bar / build-draft-changes-* / confirm-clear-session-dialog 等改造后不可达代码整体删除。
- `service/client.ts` 装饰层：删除 `agent.inviteOptions` 失效引用×7、`agent.byAgentId.copy` / `agent.byAgentId.put` 装饰块、`apps.byAppId.workflows...agentComposer`（copyFromRoster/saveToRoster）与 `snippets...agentComposer` 两段死装饰块；`publish.post` / `composer.put` / `delete` 的 onSuccess 按当前契约（`ComposerResponse` / `PublishResponse` / `RosterAgentListResponse`）重写。
- `service/client.spec.ts`：同步删除 stale 用例（copy/put/workflow agentComposer/snippet 6 个）并重写 create/publish/delete 断言，transport 探测用例从 `buildDraft.get` 改为 `composer.get`。
- 23 个 locale 的 `agent-v-2.json` 各删 233 个死 key（含复数桥引用）。

**验证：** agent 域 `npx tsc` 错误 106 → 0（全仓 166 → 60）；`service` + `features/agent-v2` 共 91 个 test 文件 823 passed（1 个既有时序 flake 除外，另案跟进）；`vp check` 通过。

**剩余缺口（不在本单范围）：** 全仓 tsc 其余 60 处悬空引用集中在 legacy workflow 域（`service/workflow.ts`、`service/workflow-generator.ts`、`app/components/workflow-shared/**`、`app/components/header/account-setting/workflow-log-archives-page` 等），与 agent 契约无关，由 post-refactor cleanup 循环扫描批次另行处置。
