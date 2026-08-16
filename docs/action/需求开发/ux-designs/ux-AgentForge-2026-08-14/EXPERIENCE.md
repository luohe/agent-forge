---
name: Agent Console MVP
status: final
created: 2026-08-14
updated: 2026-08-15
sources:
  - ../../01-需求池/brief-agent-console-mvp-2026-08-14/brief.md
  - ../../02-PRD/agent-console-mvp.md
  - ../../03-TRD/agent-console-mvp.md
---

# Agent Console MVP — Experience Spine

## Foundation

桌面 Web 优先，基于现有 Next.js Agent V2 Configure 页面与 `@langgenius/dify-ui`。DESIGN.md 是视觉身份契约；本文件规定信息架构、行为、状态、交互、可访问性和关键旅程。

核心工作方式是 **边改边测**：配置与调试并置，用户修改 Agent 行为后，用最短路径保存并验证。现有双栏 Workspace、Orchestrate 配置面板、Preview/Build surface、Chat renderer、Detail Sidebar 和 Roster 组件都优先复用。

组件命名与 DESIGN.md `## Components` 保持同一集合：Orchestrate Panel / Orchestrate Section / Save Bar / Debug Panel（含 Debug Header、Chat Composer、Message & Reasoning）/ Agent Roster Item / Inline Status。

双栏工作台以两个带名 region 划分：左侧 region “Agent 配置”，右侧 region “Agent 调试”。两区提供快速跳转（skip link 或标题级导航），使屏幕阅读器与键盘用户可在配置与调试之间直接切换，无需线性穿越整列表单。

最小侵入原则：

- 现有布局、配置项、模式入口和详情页保留原位；
- MVP 不删除未来能力；
- 尚未接通运行链的能力 disabled 并说明原因；
- 主流程优先修复路由、数据、保存/运行关系、SSE 和停止状态；
- 页面身份是 Agent，运行绑定 App 属于内部机制，不要求用户理解。

## Information Architecture

| Surface | Reached from | Purpose |
|---|---|---|
| 工作室创建弹窗 | 工作室“创建空白应用” | 选择 Agent V2 并创建 App shell + roster Agent |
| Agent Roster `/agents` | 主导航 Agents / 创建后返回 | 找到、筛选、重新进入当前工作空间 Agent |
| Configure `/agents/{agentId}/configure` | 创建成功 / Roster item | 同屏配置与调试 Agent |
| Configure 左面板 | Configure | 定义模型、Prompt 和现有能力配置；显示保存状态 |
| Configure 右面板 | Configure | Build/Preview/Console 对话与运行反馈；显示当前配置来源 |
| Detail Sidebar | Agent detail | Agent 身份与现有 Configure/Access/Logs/Monitoring 导航 |
| Working Directory panel | 右面板已有入口 | 保留现有位置；仅在真实接通时可用 |
| Chat Features panel | 右面板已有入口 | 保留现有位置；仅在真实接通时可用 |

P0 的核心落点是 Configure，但其他现有 surface 不删除。不可用入口必须呈 disabled 或受控不可用状态，不能指向 404、空白页或静默失败。

**工作室默认列表边界：** Agent V2 不出现在工作室默认“全部应用”网格。用户创建 Agent V2 后由独立 `/agents` 承接；工作室默认列表继续只展示 legacy 应用类型。此边界在实现时必须双向落实，避免同一 Agent 在两处重复出现。

### Surface Closure

| 已确认需求 | 交付 surface |
|---|---|
| 创建 Agent V2 | 工作室创建弹窗 |
| 创建后不 404 | Configure route |
| 找回 Agent | Roster |
| 边改边测 | Configure 双栏 Workspace |
| 知道配置是否生效 | 左侧底部状态 + 右侧配置来源提示 |
| 流式回复、多轮、停止 | 右侧 Chat surface |
| 未接通能力仍保留 | 原 section / 原入口 disabled 状态 |
| 重新进入 | Roster → Configure + 最小消息恢复 |

## Voice and Tone

微文案准确、克制、可执行。品牌姿态见 DESIGN.md Brand & Style。

| Do | Don't |
|---|---|
| “还需要选择模型。” | “配置错误。” |
| “有未保存更改。当前调试仍使用上次保存的配置。” | “Draft dirty.” |
| “已保存。下一条消息将使用新配置并开始新会话。” | “Success!” |
| “正在停止…” / “已停止。” | “任务失败：499。” |
| “暂未接入当前 Agent Runtime。” | “敬请期待 🚀” |
| “连接中断。你可以重试或开始新会话。” | “Unknown network error.” |

术语规则：

- 用户可见：Agent、配置、调试、会话、保存、停止；
- 用户不可见：App shell、active snapshot、Runtime Session、task ownership、Redis stream；
- Agent V2 与 legacy Agent 的入口文案需明确区分，避免两个同名 Agent 卡片无说明。

## Component Patterns

行为规范；视觉见 DESIGN.md Components。

### Agent Roster Item

- 点击主区域进入 Configure。
- P0 状态只承诺“待配置 / 可调试”；Published/Draft 可保留现有筛选，但不得覆盖 readiness 语义。
- 创建入口若保留在 Roster，必须复用工作室同一创建链路。
- 不可用 quick action 不显示或 disabled 并解释。

### Orchestrate Panel / Orchestrate Section

- 保留现有 Model、Prompt、Skills、Files、Tools、Knowledge、Advanced 顺序和位置。
- 已接通 section 正常编辑。
- 未接通 section disabled，并在 section 标题、入口或首个不可用控件附近说明原因。
- 禁用不得阻断滚动或影响其他 section。
- 缺失必要配置时，错误摘要可将焦点移动到对应 section。

### Save Bar

- 保留现有底部操作区。
- 配置状态持续显示，不依赖 Toast。
- Dirty 时调试仍可阅读，但发送前必须保存。
- 保存失败保留本地修改。
- 若 Publish 继续存在，必须与“保存后可调试”分离；不能暗示发布是 Console 调试前置。

### Debug Header

保留现有 Build/Preview、Working Directory、Chat Features 和刷新入口的位置。P0 以“已保存配置的单一调试”为主路径：保留的模式入口位置不变，但当前只有真实接通的调试模式可用，其余 mode/action disabled 并附原因，不构成第二条冲突主路径。行为增量：

- 显示“当前调试使用已保存配置”；
- Dirty 时显示“有未保存更改”；
- 保存后显示 pending-new-session 提示；
- 未接通 mode/action disabled 并附原因；
- 新会话/刷新操作有可理解的确认语义。

P0 现有入口的默认处置：

| 入口 | P0 处置 |
|---|---|
| Build / Preview 模式 | 保留位置；仅真实接通模式可用，其余 disabled 并说明 |
| Working Directory | 保留入口；未接通则 disabled 并说明 |
| Chat Features | 保留入口；未接通则 disabled 并说明 |
| Suggested Questions | 无 Agent App API，P0 隐藏或 disabled |

### Chat Composer

- 配置 not-ready 时禁用发送，并显示缺失项与定位动作。
- Dirty 时输入可保留，但提交动作引导先保存。
- Starting/streaming/stopping 期间同 Conversation 禁止再发送。
- Stop 替代 Send 时保持键盘和屏幕阅读器可识别。
- 所有终态恢复可发送状态。

### Message and Reasoning

- Streaming 文本逐步追加，不强制自动滚动已上翻用户。
- Reasoning 可折叠；默认行为沿用现有组件。
- Tool events 非 P0 依赖；若历史 `agent_thoughts` 可用，复用现有折叠展示。
- Partial answer 在失败或停止后保留。

## State Patterns

状态处理提及颜色语义时按 `{colors.*}` 引用 DESIGN.md token，不写死颜色。

### Roster 状态（`/agents`）

| State | Trigger | Treatment | Available actions |
|---|---|---|---|
| loading | 进入 `/agents` | 列表骨架，不显示错误空态 | 无 |
| empty | 当前工作空间无 Agent | `{colors.text-tertiary}` 说明“还没有 Agent”，提供创建入口 | 创建 Agent |
| success | 有可见 Agent | 列表项显示名称、图标、配置状态、更新时间 | 进入 Configure |
| error | 列表查询失败 | 说明加载失败，不清空为“空态” | 重试 |
| permission_denied / not_found | 无权限或资源不存在 | 受控不可发现处理，不泄露名称/绑定/存在性 | 返回可访问入口 |

### 配置状态

| State | Trigger | Treatment | Available actions |
|---|---|---|---|
| loading | 进入 Configure | 现有 page loading/skeleton | 无 |
| load_error | 配置查询失败 | 面板内错误，解释未加载 | 重试、返回 Roster |
| needs_configuration | 初始模型/Prompt 不完整 | 左侧标识缺失项（`{colors.warning}`）；右侧禁发 | 定位模型/Prompt |
| clean | 已保存且无本地修改 | “已保存，可调试”（`{colors.success}`） | 编辑、发送 |
| dirty | 表单发生修改 | “有未保存更改”（`{colors.warning}`）；右侧继续显示旧配置来源 | 保存、放弃 |
| saving | 保存请求中 | 固定操作区显示进度（`{colors.activity}`），防重复 | 等待 |
| save_error | 保存失败 | 保留 dirty 和输入（`{colors.destructive}`） | 重试 |
| pending_new_session | 保存成功且已有会话 | 当前历史保留；提示下一条用新配置开启新 Conversation | 发送、新会话 |

### 调试状态

| State | Treatment | Exit |
|---|---|---|
| unavailable | 缺 binding/readiness 或模式未接通 | 修复配置/管理员处理 |
| idle | 输入可用 | Send |
| starting | “正在连接…”（`{colors.activity}`）；防重复发送 | 首个事件 / error / stop |
| streaming | 文本或 reasoning 增量；Stop 可用 | message_end / stop / error |
| stopping | “正在停止…”；禁重复 Stop | agent_stopped / message_end / error |
| completed | 完整回答，usage 可选 | 回到 idle |
| stopped | 中性“已停止”（`{colors.neutral}`），保留 partial | 回到 idle |
| failed | 保留 partial，显示原因和动作（`{colors.destructive}`） | 重试/新会话 |
| restoring | 加载已落库消息 | success / recover_error |
| recover_error | 不阻塞新会话 | 新会话/重试 |

not_found / permission_denied 在 Configure 与 Detail 也按受控不可发现处理，不渲染空白页、不无限 loading、不泄露资源信息。

### 保存后的会话策略

已确认：保存不立即清空当前对话。

1. 保存成功；
2. 当前历史留在右侧；
3. Header 显示“下一条消息将使用新配置并开始新会话”；
4. 用户发送下一条消息时创建新 Conversation；
5. 旧 Conversation 不与新 snapshot 的上下文混合。

## Interaction Primitives

- 点击/键盘激活 section、保存、发送、停止和新会话。
- `Tab` 顺序按左面板从上到下，再进入右面板 Header、消息和 Composer；若现有页面顺序不同，按 DOM 阅读顺序保证可预测。
- `Ctrl/Cmd + Enter`：[ASSUMPTION] 在 Chat composer 发送；需与现有 Chat 快捷键一致后确认。
- `Esc`：关闭当前 popover/dialog，不清除未保存配置或消息。
- 面板独立滚动；用户上翻消息后，不因 streaming 强制跳到底部，提供“回到最新”动作。
- 新会话/清空会话使用现有确认 Dialog；保存后的延迟切换无需额外弹窗。
- 禁止 hover-only 核心操作；隐藏操作必须能通过键盘聚焦发现。

## Accessibility Floor

- 目标 WCAG 2.2 AA，沿用现有 UI 系统的对比度和 focus tokens。
- 双栏以两个带 accessible name 的 region 划分（“Agent 配置”“Agent 调试”），提供区域间跳转；焦点顺序在区域内按 DOM 阅读顺序。
- 所有状态由文字表达，颜色和图标仅辅助。
- 保存状态使用非侵入式 status region；从 saving → saved 可被屏幕阅读器读到，但避免反复播报 autosave（本期采用显式保存）。
- pending-new-session 提示进入 status region 播报一次，并在 Composer 附近保留持久可读文本，不只依赖顶部瞬时提示。
- Streaming 使用节流后的 live region 或按回合完成后摘要播报，不能每个 token 触发朗读。
- starting/streaming/stopping 期间发送禁用时，用 busy/disabled 语义并附可读原因；Stop 出现时保持焦点不丢失。
- Stop 按钮有明确 accessible name 和 pressed/busy 语义。
- Disabled 能力仍可让辅助技术读到不可用原因；不要用不可聚焦的纯 tooltip 作为唯一说明。
- 错误摘要链接/按钮将焦点移动到缺失配置项。
- Reasoning disclosure 使用原生可聚焦 button，键盘可展开/收起，并暴露 expanded/collapsed 状态；“回到最新”控件可键盘聚焦并有明确 accessible name。
- 尊重 `prefers-reduced-motion`；不依赖闪烁或连续脉冲。
- 无障碍文本不暴露内部错误码、App ID、snapshot 或 task 实现细节。

## Responsive & Platform

| Viewport | Behavior |
|---|---|
| 宽桌面（推荐 ≥ 1200px） | 保持现有左配置、右调试双栏；现有比例约 41/59。 |
| 常规桌面（约 1024–1199px） | 双栏继续；侧栏可折叠；右侧附加 side panel 不应挤压主 Chat。 |
| 窄桌面/平板横屏 | [ASSUMPTION] 保留现有布局能力，必要时通过现有入口折叠 side panel；不在 MVP 新增完整 Tab 化重排。 |
| 移动/平板竖屏 | 非主要创作面；至少不崩溃并能看到受控提示。完整 Agent 配置不作为 MVP 验收。 |

继承现有明暗主题和国际化。新增文案必须适应中英文长度：状态区域允许多行、不截断关键信息，不用固定像素容器承载状态句；实现时以中英文最长态验证换行不遮挡操作。

## Inspiration & Anti-patterns

### 延续现有 Dify

- 双栏工作台：配置与验证并置。
- Agent Orchestrate section、Preview Chat、Detail Sidebar、Roster card。
- Semantic token、Dialog、Toast、Tooltip、ScrollArea、Chat renderer。

### 明确拒绝

- 为 MVP 重做品牌或整体页面；
- 删除未来 section 以获得表面简洁；
- 未接通能力保持可编辑并在执行时静默失败；
- 保存后立即清空对话；
- 将 Publish 误作 Console 调试前置；
- 将用户停止显示为系统错误；
- 让用户理解 App shell、snapshot、Runtime Session 才能完成任务；
- 大量空白未来页面或导航入口指向 404。

## Key Flows

US 映射（PRD `## 7. 用户故事`）：

| PRD US | 覆盖 |
|---|---|
| US-1 创建 Agent V2 | Flow 1 |
| US-2 浏览独立列表 | Flow 4 + Roster 状态 |
| US-3 进入 Configure | Flow 1 / Flow 4 |
| US-4 保存最小配置 | Flow 1 / Flow 2 |
| US-5 流式调试 | Flow 1 |
| US-6 停止执行 | Flow 3 |
| US-7 重新进入和恢复 | Flow 4 |
| US-8 错误恢复 | 各 Flow 的失败分支 |

### Flow 1 — 首次跑通（林涛，团队 Editor，周一上午）｜US-1/3/4/5

1. 林涛从工作室“创建空白应用”选择 Agent V2。
2. 创建完成后直接进入 Configure；没有 404。
3. 左侧现有配置面板显示所有原 section；模型与 Prompt 可用，未接通能力保留但标注不可用。
4. 右侧保留现有调试 surface，因配置未就绪而禁用发送，并列出缺失项。
5. 林涛选择模型、填写 System Prompt。
6. 底部状态变为“有未保存更改”；右侧说明仍使用已保存配置。
7. 林涛保存；状态变为“已保存，可调试”。
8. 他输入一条测试问题并发送。
9. **高潮：第一段流式回复出现，随后正常完成；页面恢复输入，并明确该回合使用已保存配置。**
10. 林涛发送第二条依赖上下文的问题，确认多轮有效。

失败分支：保存失败则修改保留；模型不可用则错误定位到模型字段；SSE 中断保留 partial 并提供重试/新会话。

### Flow 2 — 边改边测（林涛，首次回答偏离预期）｜US-4/5

1. 林涛阅读右侧回答，发现风格不符合团队要求。
2. 他在左侧修改 System Prompt，右侧历史保持可见。
3. 配置状态显示“有未保存更改”；右侧显示“当前仍使用上次保存的配置”。
4. 林涛保存。
5. 当前对话不被清空；Header 提示“下一条消息将使用新配置并开始新会话”。
6. 林涛发送同一个测试问题。
7. 系统在后台创建新 Conversation，并使用新 active snapshot。
8. **高潮：新的回答出现在同一工作台中，林涛可以用眼前保留的旧结果做对照，确认 Prompt 改动有效。**

失败分支：若保存与发送竞态，发送必须等待保存成功；保存失败则不切新 Conversation。

### Flow 3 — 停止失控运行（林涛，Agent 响应过长）｜US-6

1. 林涛发送测试问题，页面进入 streaming。
2. 回答持续生成且方向错误，他点击 Stop。
3. 页面进入“正在停止”，防止重复点击和同 Conversation 再发送。
4. 已收到文本保留。
5. 服务端最终返回 `agent_stopped`。
6. **高潮：状态变为中性的“已停止”，输入恢复；林涛继续修改左侧配置，不需要刷新页面。**

失败分支：Stop 请求登记后连接断开，页面进入可恢复失败状态，不永久停留在 stopping。

### Flow 4 — 重新进入（林涛，午后继续调试）｜US-2/3/7

1. 林涛从 `/agents` 找到上午创建的 Agent。
2. Roster item 显示“可调试”和更新时间。
3. 点击进入 Configure。
4. 保存配置恢复；右侧尝试恢复最近调试消息。
5. **高潮：林涛无需重新配置即可继续；即使历史恢复失败，仍可立即开始新会话。**

## Open Questions

以下为非阻塞项，快速路径暂留 `[ASSUMPTION]`：

1. Chat 发送快捷键是否为 `Ctrl/Cmd + Enter`，需核对现有 Chat 行为。
2. 窄桌面是否需要新增“配置 / 调试”视图切换，MVP 暂不新增。
3. **[实现前必须澄清]** Roster 保留 Published/Draft 筛选时，如何与“待配置 / 可调试”readiness 并存而不混淆；建议在实现前明确二者是否合并或分层展示。
4. Build/Preview 两模式在后端真实可用性核验后的具体 disabled 文案。
5. Access/Logs/Monitoring 哪些可在 P0 保持可点击，取决于路由和合同验收。
