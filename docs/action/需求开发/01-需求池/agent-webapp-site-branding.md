# Agent Web App 运行页渲染 site 品牌配置

> 状态: 已废弃 | 日期: 2026-10-14 | 口径: 产品确认运行页不渲染其余 site 品牌字段，本需求不做

## 关联文档

- 数据来源（已通）: 详情页品牌设置写入 `console/api/apps/{id}/site`，运行页 `GET /api/site` 正确返回全套字段
- 姊妹改造: [agent-detail-observability](./agent-detail-observability.md)（详情页 access 卡接通，卡1 已把管理端 site 数据接通）
- 架构背景: 新 agent 运行页是 Claude Agent SDK 原生 UI，不复用老 Dify chat 运行页
- PRD: 待写 `../02-PRD/agent-webapp-site-branding.md`

---

## 一句话需求

Agent 的 web app 运行页（`/agent/{code}`，Claude 原生聊天 UI）当前只渲染了 site 的 **title + 图标**，管理端"品牌设置"里填的**描述、主题色、输入框提示、免责声明、版权、隐私政策**等字段**数据都正确保存和返回，但运行页 UI 没有消费**。需要给运行页补上这些 site 品牌字段的渲染。

**优先级**：中（可用性；用户已能填但看不到效果，体验割裂）。

---

## 问题现象（浏览器实测 2026-09-12）

- 管理端品牌设置 modal 能填能存（走 `console/api/apps/{id}/site`）。
- 运行页 `GET /api/site` 返回体**含全套字段**：`title` / `description` / `icon` / `icon_background` / `default_language` / `chat_color_theme` / `input_placeholder` / `custom_disclaimer` / `copyright` / `privacy_policy` 等，值都正确。
- 但运行页 UI 只显示了 title 和图标，其余字段**填了不展示** → 用户感知"品牌设置没用"。

## 根因（代码核实 2026-09-12）

渲染链路：`web/app/(shareLayout)/agent/[token]/page.tsx` → `PublishedAgentSessionChat` → `AgentSessionChat`（`web/features/agent-v2/agent-detail/configure/components/preview/agent-session-chat.tsx`）。

site 数据经 `useGetWebAppInfo()`（`web/service/use-share.ts:70`）拿到，但 `published-agent-session-chat.tsx:26-29` **只透传了 4 个字段**（title→agentName、icon/icon_background/icon_type→图标）。`AgentSessionChat` 的 props 类型 `AgentSessionDisplay`（`agent-session-chat.tsx:73-79`）**只有 name/icon/soulConfig**，其余 site 字段根本没有入口。

**这不是 bug，是功能未接**：需要给 `AgentSessionChat` 新增 props + 渲染位，并从 `published-agent-session-chat.tsx` 透传。

## "数据有但 UI 没渲染"的字段清单

| 字段 | 运行页现状 | 老 Dify chat 运行页如何渲染（参照） |
|---|---|---|
| **description** | ❌ 欢迎页/空状态用 i18n 硬编码（`agent-session-chat.tsx:123-125`） | `embedded-chatbot/chat-wrapper.tsx:271-332` 欢迎页描述卡片（可展开/收起） |
| **chat_color_theme / _inverted** | ❌ 无 ThemeBuilder，主题色不生效 | `chat-with-history/index.tsx:37`、`embedded-chatbot/index.tsx:41` `themeBuilder.buildTheme(...)` |
| **input_placeholder** | ❌ 写死 `IDLE_INPUT_PLACEHOLDER='Message…'`（`agent-session-chat.tsx:24-25,453`） | `chat/index.tsx:287` `customPlaceholder ?? site.input_placeholder` |
| **custom_disclaimer** | ❌ 无渲染位 | 老 chat 运行页亦未明确渲染（text-generation `info-modal.tsx` 用到，另一形态） |
| **copyright** | ❌ 无 poweredBy/版权页脚 | `embedded-chatbot/index.tsx:83`、`header/index.tsx:93` |
| **privacy_policy** | ❌ 无渲染位 | 老 chat 运行页亦未明确渲染 |
| **default_language / show_workflow_steps / use_icon_as_answer_icon** | ❌ 运行页未消费 | — |
| title + 图标 | ✓ 已生效（顶栏名 + 空状态大图标，`agent-session-chat.tsx:104-115,434`） | 同 |

## 范围与优先级建议（待用户确认）

- **高优先（用户最直观感知）**：`description`（欢迎语）、`chat_color_theme`（主题色）、`input_placeholder`（输入框提示）。
- **次要（偏合规）**：`copyright`、`privacy_policy`、`custom_disclaimer`（页脚/免责声明，需新增 UI 位）。
- 每一项都要给 `AgentSessionChat` 加 prop + 渲染位；主题色还要接 ThemeBuilder。分项独立，可分批做。

## 过渡处置（2026-09-12）

在本需求实现前，**管理端详情页 access 卡的"品牌设置"按钮已临时隐藏**（`web-app-access-card.tsx`），避免"能填但运行页不生效"误导用户。实现本需求后需**恢复该按钮**。这是本需求的退出条件之一。

## 关联处置：自定义前端按钮已删除（2026-09-12）

同批把 access 卡的**"自定义前端"（Customize）按钮彻底删除**（不是隐藏），因为它对新 Claude Agent runtime 是**协议不兼容的死功能**：

- 该按钮打开 `CustomizeModal`，引导用户 clone 开源模板 `langgenius/webapp-conversation`、填 `NEXT_PUBLIC_API_URL`（= `App.api_base_url`，指向老 `/v1` service API）自建前端。
- 该模板硬依赖老 Dify service API 协议：`/v1/chat-messages`、`/conversations`、`/messages`、`/parameters`（模板 `service/index.ts` 确认）。
- 而这套引擎**已被移除**：`api/services/app_generate_service.py:158` 对 `mode=agent` 的 `/chat-messages` 直接 `raise NotImplementedError("Workflow engine removed")`。新 runtime 只暴露 `/api/agent/sessions`（SSE）协议。
- 结论：用户照模板部署出的前端，首个 `chat-messages` 调用即 500。补 `api_base_url` 仅消除按钮灰态，功能仍连不通。

**删除范围**：`web-app-access-card.tsx` 的 Customize 按钮、`CustomizeModal` 渲染、`customizeConfig`/`apiBaseUrl`/`showCustomizeModal` 相关变量与 state。`CustomizeModal` 组件本身（`app/components/app/overview/customize/`）是老 Dify app overview 共用组件，**未删**。

**若未来要为新 agent 提供"自定义前端"能力**：需为 `/api/agent/sessions` SSE 协议提供新的开源前端模板（或协议适配层），再重建入口——是独立需求，不属于本 site-branding 需求。
