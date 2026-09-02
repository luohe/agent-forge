# Agent 会话前端接入 assistant-ui（前端实现选型）

> 状态: 已完成 | 日期: 2026-09-02 | 用途: assistant-ui 接入评估结论 + 路线图，新 session 冷启动交接
>
> **结项说明（2026-09-02）：本需求的前端渲染层职责（Phase 0/1/2）已全部落地并核实，予以结项。** preview 会话渲染层已接入 assistant-ui（`agent-preview-session-chat.tsx` 用 `AssistantRuntimeProvider` + `useExternalStoreRuntime` + `<PreviewThread>` + `toThreadMessageLike`，`web/package.json` 已加 `@assistant-ui/react`）；工具调用已贯通（`session-stream-adapter.ts` 提取 tool_use/tool_result → `session-command-state.ts` `ToolInvocation`/`reduceToolEvent` → `preview-message-converter.ts` 转 native tool-call part）。**下方第一、二、三节中描述为"当前现状/尚未实现"的 Phase 1/2 目标（渲染层仍用 Dify `<Chat>`、工具数据不进 messages）均为实现前基线，现已完成。**
>
> **Phase 3（后端 HITL 双向通道 + 前端审批 UI）已转独立需求跟进，不在本需求范围内**：见 [agent-permission-hitl](./agent-permission-hitl.md)（P0，权限模式 + HITL `can_use_tool` 反向通道）。该需求完成前，运行时仍硬编码 `permission_mode="bypassPermissions"`；其前端审批卡片部分复用本文 Phase 3 节评估的 assistant-ui `respondToApproval`/`ToolApprovalOption` 能力。
>
> **已定方案（2026-08-30）：选定路线 A「完全接入」，范围仅限新 SSE preview 会话路——渲染层 100% 换 assistant-ui、不留 Dify `<Chat>`；底层保留自研 SSE 状态栈（ExternalStore 接法）；build 旧路与共享 `base/chat` 均不在范围、不碰。详见第四节。**
>
> **Phase 0 spike（2026-08-30）：结论 = GO。** 源码级验证：依赖无冲突（zod 两侧均 4.4.3）、流式增量 PASS（我方引用稳定性恰好命中 assistant-ui 缓存条件）。**修正发现**：工具渲染（第2项）前置压着两段自研状态层改造（SSE adapter 提取 tool + reducer/类型扩 tool 状态），非纯前端接线。详见第三节 Phase 0/1。

## 关联文档

- **上游需求（这是它的实现选型）**: [agent-edit-publish-frontend](./agent-edit-publish-frontend.md)
- **TRD（技术方案，Phase 1+2 前端）**: [agent-chat-assistant-ui](../03-TRD/agent-chat-assistant-ui.md)
- 后端地基（前端全挂其上）: [agent-config-injection-decisions](../10-决策记录/agent-config-injection-decisions.md)
- 总体规划（第二期可用性）: [roadmap](../00-总体规划/roadmap.md)

---

## 一句话需求

把 agent-v2 **新 SSE preview 会话前端**的渲染层**完全接入**开源 React 库 [assistant-ui](https://github.com/assistant-ui/assistant-ui)（v0.15.17，MIT，11.9k★），补齐 [agent-edit-publish-frontend](./agent-edit-publish-frontend.md) 里缺失的**工具调用渲染 / HITL 审批 UI / 附件**等交互。

**优先级**：中（第二期可用性子需求，与 agent-edit-publish-frontend 同批）。

### 范围边界（关键，2026-08-30 用户确认）

- **在范围**：agent-v2 **新 SSE preview 会话路**（`agent-preview-session-chat.tsx` + 自研状态栈 + 渲染）。渲染层 100% 换 assistant-ui，**不留 Dify `<Chat>`**。
- **不在范围、不碰**：**build 等旧路尚未对接新 agent，本期不管**（`chat-conversation.tsx`/`chat-session.tsx`/`chat-runtime.tsx` 原地保留，继续用 `base/chat`）。
- **一行不改**：共享 `@/app/components/base/chat`（73 个消费者）——build 旧路还在用它，其余消费者全不受影响。
- **"完全替换"的准确含义**：preview 路**渲染层**完全不依赖 Dify `<Chat>`；**不是**删 `base/chat`，**也不是**换底层 runtime（底层仍走 ExternalStore + 自研 SSE 状态栈，见结论2/第四节）。

---

## 一、最关键的定性结论（先读这个）

### 结论 1：assistant-ui 是**纯前端库**，不含后端

README 自我定位 = "The frontend library for AI agents"，必须 "connect to your own backend"。仓库内 `packages/cloud` 是其**商业托管服务**客户端、`python/*` 是绑它自家 `assistant-transport` 协议的 **demo**，都不是可自托管的后端。

**含义**：我们的容器化 Claude Agent SDK + Node 代理 + SSE 链路 + 多租户边界**原样保留、无需改动**。assistant-ui 能分担的 **100% 在前端渲染层**；后端最难的 HITL 双向通道它一行都帮不上。

### 结论 2：可接入，但唯一可行的接法是「换渲染层、不换状态层」（路线②）

| 路线 | 做法 | 结论 |
|---|---|---|
| ① 换它的 runtime | 放弃自研 reducer，把 5 个 SSE 事件重写进它的 `LocalRuntime`/`assistant-transport`（后者要求**后端改协议**） | ❌ 不推荐：推翻能跑的状态层 + 长期跟随 unstable API |
| ② `ExternalStoreRuntime` | 保留自研 SSE 状态栈，写一个 `convertMessage` 把 reducer 输出映射成 `ThreadMessageLike[]`，它只做"读→渲染" | ✅ 推荐：send/stop/hydrate 主动权仍在我方 |

路线②技术支点（源码已证）：`useExternalStoreRuntime`（`packages/react/src/legacy-runtime/runtime-cores/external-store/`）；接入点 `convertMessage`（`external-store-adapter.ts:65`）；映射无损（`message`→text part、`agent_thought`→`ToolCallMessagePart`、`message_end`→complete）。

### 结论 3：破坏半径局限在 agent-v2 预览路，对现有非破坏

- 预览路**状态栈自研**（`use-agent-session`→`session-command-state`→自定义 `PreviewChatMessage[]`），但**渲染复用 Dify 全局共享的 `<Chat>`**（`agent-preview-session-chat.tsx:36 toChatList`→喂 `base/chat`）。换 assistant-ui 换的是**这层渲染**。
- `@/app/components/base/chat` 有 **73 个全局消费者，动不得** → assistant-ui 只能在 agent-v2 预览路**旁路引入**；build 旧路（`chat-conversation`/`chat-session` 走 `useChat`+`ChatInputArea`）完全不受影响。
- **必重写**：`agent-preview-session-chat.tsx` + 自研状态栈约 540–770 行 / 27–44 test（局限预览路，`chat.spec.tsx` 1389 行测 build 路不受影响）。
- 周边面板（`working-directory-panel`/`versions-panel`/`header`/`chat-features-panel`）均不 import `base/chat`，换 Thread **不波及**。

---

## 二、8 项交互：assistant-ui 原生支持度（源码核实）

> 判定档：✅ 现成组件 / 🟡 有数据模型但 UI 要自拼 / ⚠️ 仅 unstable 或 deprecated / ❌ 不提供

| # | 交互 | 支持度 | 关键 API | 证据（assistant-ui 源码） | 说明 |
|---|---|---|---|---|---|
| 1 | 文件编辑 | ❌ | — | `packages/ui/.../syntax-highlighter.tsx`、`code-diff.tsx:19` | 只有 markdown/code **只读渲染** + 纯展示 diff 卡；**须自接 Monaco/CodeMirror** |
| 2 | 对话展示（动态更新） | ✅ | `ThreadPrimitive`、`MessagePrimitive.Parts`、`useSmooth` | `MessagePartText.tsx:55`、`auto-status.ts:81` | 消息列表+文本增量+打字机（默认开）+running/complete 状态内建 |
| 3 | 斜杠工具 | ⚠️ | `unstable_useSlashCommandAdapter`、`Unstable_TriggerPopover` | `unstable/useSlashCommandAdapter.ts:34`、`TriggerPopover.tsx:96` | 检测/弹层/键盘导航齐全，但整链 `unstable_`/`@deprecated`，升级易破，须锁版本或封隔离层 |
| 4a | 权限-工具审批(HITL) | ✅ | `respondToApproval`、`ToolApprovalOption` | `tool-fallback.aui.tsx:369`、`message.ts:229` | allow/deny/多选项审批卡，接 runtime 开箱可用 |
| 4b | 权限-模式选择菜单 | 🟡 | `permission-grant`（纯展示件） | `permission-grant.tsx:10` | 无 runtime 接线；决策5"编辑者定义 publish 可选档"逻辑要自己接 |
| 5 | 暂停/发送 | ✅ | `ComposerPrimitive.Send`/`Cancel` | `ComposerSend.ts:42`、`ComposerCancel.ts:39` | 发送+运行中停止按钮，含禁用态 |
| 6 | 上传文件（附件） | ✅ | `ComposerPrimitive.Attachments`/`AddAttachment`、`AttachmentAdapter` | `ComposerAddAttachment`、`ComposerAttachmentDropzone` | 附件按钮+拖拽区+内置 image/text adapter |
| 7 | session 切换 | ✅ | `ThreadListPrimitive`、`useRemoteThreadListRuntime` | `ThreadListItems.tsx`、`index.ts:46` | 列表+切换组件现成；驱动 runtime 在 `legacy-runtime`（主推 cloud 版） |
| 8 | 新建 session | ✅ | `ThreadListPrimitive.New`→`switchToNewThread` | `ThreadListNew.tsx:24` | 新建按钮 primitive 直接接 runtime |

**总账**：现成可用 5 项（2/5/6/7/8）+ 审批真接线 1 项（4a）｜演示件要自拼 1 项（4b）｜能力齐但不稳定 1 项（3）｜基本不管 1 项（1）。

**两个易被"支持"误导的点**：
1. **文件编辑（第1项）靠不住**——库定位是聊天 UI，不碰文件编辑器。这项接不接 assistant-ui 都得自己上 Monaco/CodeMirror，是**独立需求**，不算它账里。
2. **权限（第4项）拆两半**：工具审批 4a 真现成可用；permission 模式菜单 4b（决策5核心）只有静态演示件，**帮不上多**。

**跨越前后端的硬事实**：以上"✅现成"均指**前端 UI 现成**。第4项审批 UI 再现成，后端 `can_use_tool` 双向通道（新 SSE 事件 + Runner/Node 回答端点 + SessionActor 第三种命令）它一行帮不上——那是 [config-injection 决策](../10-决策记录/agent-config-injection-decisions.md)（消息链路缺口章节）早定的**架构级后端工作**。UI 有了没通道接住，会话照样卡死。

---

## 三、接入路线图（前提：走路线②「完全接入」）

> 关键路径 = Phase 0 → 1 → 3；Phase 2 可与 3 并行。真正卡点是 Phase 3 **后端**双向通道，不是 assistant-ui。

### Phase 0 — 技术验证 Spike（go/no-go 闸门）✅ 已执行，结论 = **GO**

> 执行方式：源码级契约核对（两侧真实类型 + assistant-ui WeakMap 缓存机制），未装依赖建实机页——因结论已可从源码判定，且装依赖有 lockfile 副作用；实机跑通合并进 Phase 1 首个可运行版本。

| # | 未知点 | 结论 | 依据 |
|---|---|---|---|
| ⑤ | 依赖冲突（zod/zustand/react/radix） | ✅ **无冲突** | `web/` catalog 与 assistant-ui：**zod 两侧均 4.4.3 完全一致**（头号风险排除）；zustand 5.0.14 vs `^5.0.15`、react 19.2.8 vs `^18\|\|^19` 兼容；`radix-ui`/`react-textarea-autosize`/`assistant-*` 为**纯新增**非冲突 |
| ① | 流式增量 + 引用稳定 | ✅ **PASS** | 我方 `messages` memo 每帧新数组、`...history` 历史对象引用稳定、仅 streaming 那条（`id=run-<runId>`）每帧换新——**恰好命中** assistant-ui WeakMap（key=源对象引用）复用条件；打字机 `useSmooth` 库内 rAF 驱动，不用我方管。**唯一约束**：`convertMessage` 引用必须稳定（`useCallback([])`），否则缓存整体丢弃 |
| ③ | Composer 归属 | ✅ 可接，倾向用它的 | `onNew` 是唯一必填、发送走它；A 既全换渲染层，连 Composer 一起用得附件/发送现成 UI |
| ② | ThreadList 可接性 | 🟡 降级为 Phase 1/2 内验证 | 非 go/no-go 级——接不上可旁路（session 切换现状已 EXISTS）；`useRemoteThreadListRuntime` 在 legacy-runtime，实机验 |
| ④ | 样式工作量 | 🟡 降级为 Phase 1 内评估 | 是"投入多少"非"可行不可行"；`Thread` 组件由 shadcn 注册表生成到项目，可改挂 Dify Tailwind |

**Phase 0 最有价值的产出（修正了 Phase 1 任务构成）**：**工具调用渲染（第2项）不是纯前端接线**——tool 数据当前完全不进 `messages`（`agent_thought` 只在 SSE `raw`、reducer 只推进 sequence），前置压着"SSE adapter 提取 + reducer/类型扩 tool 状态"两段自研改造，详见 Phase 1。

### Phase 1 — 消息渲染层替换（核心，不卡后端）✅ 已实现（代码核实 2026-09-02）

> 本阶段目标已落地：`agent-preview-session-chat.tsx` 已用 `AssistantRuntimeProvider`+`useExternalStoreRuntime`+`<PreviewThread>` 替掉 Dify `<Chat>`；工具调用渲染已贯通（见下方各项，`session-stream-adapter.ts`/`session-command-state.ts`/`preview-message-converter.ts`）。以下条目为实现前的任务描述，保留备查。

只依赖后端**已上线**数据，可独立交付。
- 引 `@assistant-ui/react`（**锁版本**）；建 `AssistantRuntimeProvider`+`useExternalStoreRuntime` 空壳包住预览路。
- 写 `toThreadMessageLike` converter（**必须 `useCallback([])` 或模块级常量**——否则 assistant-ui 转换缓存被整体丢弃、全量重算，见 Phase 0 结论）；`session-command-state.ts` 输出已是稳定引用形态，无需大改（Phase 0 已证）。
- 用 `MessagePrimitive.Parts` 替掉 `toChatList`+Dify `<Chat>`。
- **第5项** send/stop 接 `onNew`/`onCancel`（`onNew` 是 ExternalStore 唯一必填）。
- **第2项 工具调用渲染（Phase 0 修正：不是纯前端接线，压着两段自研状态层前置）**：
  1. `session-stream-adapter.ts` 从 `SessionStreamEvent.raw` 解析 tool_use/tool_result 字段（现在**未提取**）；
  2. `session-command-state.ts` reducer + `PreviewChatMessage` 类型**扩 tool 状态**（现在 `agent_thought` 只推进 sequence、tool 数据完全不进 `messages`；`PreviewChatMessage` 是扁平纯文本，无 tool 字段）；
  3. converter 把 tool 状态映射成 assistant-ui `tool-call` part + Tool UI 卡片渲染。
  → 前两段与 assistant-ui 无关、是自研改造；第三段才是它帮的部分。
- 后端小活：限流等系统消息 Layer1 补翻译 +新事件（决策"低成本"项）。
- **验收**：发消息、流式显示、**工具调用实时可见**（补掉当前"空白像卡住"），视觉与 Dify 一致。

### Phase 2 — 附件 + 会话管理迁移（前端，已有能力搬家）✅ 主体已实现（代码核实 2026-09-02）

「完全接入」下把 preview 会话管理接到 assistant-ui 体系（第5/7/8项现状能跑，此阶段迁移到新体系；因 build 不在范围，无并存冲突）。
- **第6项** `AttachmentAdapter` 接 `/files`（后端已通）+ Composer 附件按钮。
- **第7/8项** session 切换/新建接它 ThreadList runtime（`useRemoteThreadListRuntime`，Phase 0 验可接性；不可接则旁路保留自研列表壳）。
- **验收**：附件可传、会话可切换/新建，行为不回退。

### Phase 3 — HITL 双向通道（前后端协同，最重）➡️ 已转独立需求 [agent-permission-hitl](./agent-permission-hitl.md) 跟进（2026-09-02）

> 本需求（assistant-ui 前端渲染）已结项，Phase 3 不在其范围。后端 `can_use_tool` 双向通道 + 前端审批 UI 由 [agent-permission-hitl](./agent-permission-hitl.md)（P0）统一交付；其完成前运行时仍硬编码 `permission_mode="bypassPermissions"`（`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`）。下方为原路线图评估，保留供 permission-hitl 实现时参考（assistant-ui 侧 `respondToApproval` 能力）。

铁律：permission 菜单只要放非 bypass 档，SDK 就发 `can_use_tool`，无 HITL 通道接住则**会话卡死**。前后端必须成对交付。
- **后端（架构级，决策文档已列）**：① `build_options` 去 bypass、传 `can_use_tool` 回调；② 中性 union+SSE 新增 `permission_request`/`question`；③ Runner/Node 新端点 `POST /sessions/{id}/permissions/{request_id}`；④ SessionActor writer 接**第三种命令**解开在途请求。
- **前端（assistant-ui 帮的一半）**：converter 扩展→`ToolCallMessagePart.approval`+`options`；审批 UI；`respondToToolApproval` 回调走**我方 SSE 通道**发后端；AskUserQuestion/ExitPlanMode 选项卡片；permission 菜单（4b，自接）。
- **验收**：非 bypass 运行，危险工具走审批，AskUserQuestion 可答。

### Phase 4 — 收尾

删预览路死代码（旧 `toChatList`/`PREVIEW_CHAT_CONFIG` shim/`chat-config.ts` 的 `<Chat>` shim）；依赖升级策略文档（锁版本+定期跟随）；全预览路回归。

### 独立并行轨（不排进关键路径，与 assistant-ui 无关）

| 项 | 说明 |
|---|---|
| 第1项 文件编辑 | `.claude/` 配置目录编辑器（edit 态核心新界面），后端接口已通，自起 Monaco/CodeMirror |
| 第3项 slash | Claude Code 原生 slash 走文本透传；它的 slash 在 unstable，大概率自己做 |

---

## 四、方案决策（已定：A 完全接入）

**决策（2026-08-30，用户拍板）：选 A（完全接入）。** 触发这个选择的关键澄清：**build 等旧路尚未对接新 agent、本期不用管**——这消除了 A 原本最大的顾虑（与 build 旧路/共享 `<Chat>` 并存冲突），A 的风险由"中"降到"低"。

- **A（完全接入 / 本文路线图）✅ 选定**：新 SSE preview 路渲染层整体换 assistant-ui，三项缺口用它组件补。范围只限 preview 路（见"范围边界"），build 与 `base/chat` 不碰。代价 = 吃"渲染必须活在它 Provider 里"+reducer 改稳定引用+锁版本跟随；因 build 不在范围，"两套体系并存"不构成本期负担。
- **B（最小侵入）❌ 未选，留档**：第2/6项自己接、仅第4项借 assistant-ui `approval` 数据模型。B 的优势（不引运行时库）在"build 不用管、preview 路可干净整体替换"的前提下不再关键，故不选。

> **落地约束（承接决策）**：① 底层仍走 **ExternalStoreRuntime + 自研 SSE 状态栈**（不换 runtime、不改后端协议，见结论2）；② `@assistant-ui/react` **锁版本**，`unstable_`/`@deprecated` API（如 slash）自封隔离层；③ Phase 0 spike 仍是 go/no-go 闸门——验流式全量重算性能 + 依赖冲突，过不了再回退 B。

---

## 五、assistant-ui 文档与 API 参考索引（实现时查）

源码已下载至 `/Users/xiazhiqiang14/o2o/assistant-ui`（v0.15.17）。仓库内自带完整文档，实现时按需读：

| 用途 | 路径（相对 assistant-ui 仓库根） |
|---|---|
| **接入方式（路线②核心）** | `apps/docs/content/docs/runtimes/custom/external-store.mdx` |
| ExternalStore API 参考 | `apps/docs/content/docs/(reference)/api-reference/external-store/runtime.mdx` |
| 选 runtime 指南 | `apps/docs/content/docs/runtimes/pick-a-runtime.mdx` |
| 消息渲染 primitive（第2项） | `apps/docs/content/docs/primitives/{message,thread}.mdx` |
| 输入/发送/附件 primitive（第5/6项） | `apps/docs/content/docs/primitives/{composer,attachment}.mdx` |
| 会话列表 primitive（第7/8项） | `apps/docs/content/docs/primitives/thread-list.mdx` |
| 工具 UI / HITL（第4a项） | `apps/docs/content/docs/tools/`、`packages/ui/.../tool-fallback.aui.tsx` |
| **精确类型契约**（实现对字段） | `api-surface/assistant-ui__core.ts`（6477 行签名快照）、`api-surface/assistant-ui.ts` |
| 参考实现：AskUserQuestion 卡片 | Anthropic 官方 demo `ask-user-question-previews`（同一套 Agent SDK，仅本地 demo 勿上生产） |

---

## 六、待核实项（实现前回查代码/SDK）

**Phase 0 已验掉（2026-08-30）**：
- ~~依赖冲突~~ → 无冲突，zod 两侧均 4.4.3、zustand/react 兼容，radix-ui 等纯新增。
- ~~流式增量 + reducer 稳定引用~~ → PASS，我方 `messages`/`...history` 引用形态恰好命中 assistant-ui WeakMap 缓存；`convertMessage` 需 `useCallback([])`（唯一实现约束）。

**已实现（代码核实 2026-09-02，原为 Phase 1/2 待回查项，现已落地）**：
- ~~第2项前置：`session-stream-adapter.ts` 从 `raw` 提取 tool 字段 + `session-command-state.ts`/`PreviewChatMessage` 扩 tool 状态~~ → 已实现（`session-stream-adapter.ts` 提取 tool_use/tool_result；`session-command-state.ts` 有 `ToolInvocation`/`reduceToolEvent`/`toolInvocations`；`preview-message-converter.ts` 转 native tool-call part）。
- ~~`useRemoteThreadListRuntime` 接入 vs 旁路取舍、Dify Tailwind 挂 primitive 样式工作量~~ → 已随 Phase 1/2 落地（渲染层已在 assistant-ui `AssistantRuntimeProvider` 下运行）。

**已转出（Phase 3，不在本需求范围）**：
- 后端 HITL 双向通道完整改动面（`can_use_tool` 回调 + SSE `permission_request`/`question` 事件 + Runner/Node 回答端点 + SessionActor 第三种命令）+ 前端审批 UI，已转独立需求 [agent-permission-hitl](./agent-permission-hitl.md)（P0）统一跟进；另见 [config-injection 决策](../10-决策记录/agent-config-injection-decisions.md) 待核实项。其完成前运行时仍硬编码 `permission_mode="bypassPermissions"`。

> **文档不等同代码事实**：本文结论基于 2026-08-30 对 assistant-ui v0.15.17 与当前 dify 前端的只读审计，实现前须回查两侧当前代码。
