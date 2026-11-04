# 插件反向调用 App 接入 Claude Agent Runtime（extension endpoint → agent 桥）

> 状态: 草稿 | 日期: 2026-11-04

## 关联文档

- 同源调研：extension endpoint / trigger / 自定义端点三端口对比（会话审计，未单独立档）
- 相关需求: [plugin-trigger-agent](./plugin-trigger-agent.md)（插件→agent 的另一条异步通道，trigger 链）；[trigger-agent-runtime-bridge](./trigger-agent-runtime-bridge.md)
- 相关 bug: [custom-endpoint-not-wired](../11-系统缺陷/custom-endpoint-not-wired.md)（同源的另一处"配置面在、执行链缺"，相互独立）

---

## 一句话

官方 extension endpoint 类插件（旗舰用例：Slack Bot）通过 inner API `/invoke/app` 反向调用应用，但该链路完全不认识 `AppMode.AGENT`——任何此类插件对 AgentForge agent 调用 `app.chat.invoke` 必挂。需要为 `AppMode.AGENT` 打通"插件事件 → 同步调用 → 返回 agent 答复"的反向调用链。

## 优先级

**P2**——生态兼容面（官方 Slack Bot 等插件直接不可用），但有手动 webhook 与 Service API 两条替代路径兜底，不阻塞任何现网 agent。

## 背景（实证，2026-11-04 只读验证）

1. **官方场景**：Dify 官方开发指南 [Develop A Slack Bot Plugin](https://docs.dify.ai/en/develop-plugin/dev-guides-and-walkthroughs/develop-a-slack-bot-plugin) 的模式：插件 settings 声明 `type: app-selector` 字段，用户在**建 endpoint 实例的表单里选 app**，插件代码 `self.session.app.chat.invoke(app_id, query, response_mode="blocking")` 反向调用，拿到 `answer` 后回贴 Slack。绑定关系长在**插件自身表单**里，不是平台的统一绑定界面。
2. **本仓库现状（逐行核实）**：
   - inner API 路由活：`api/controllers/inner_api/plugin/plugin.py:326`（`/invoke/app`）、`:491`（`/fetch/app/info`），`plugin_inner_api_only` 鉴权链完整。
   - **AGENT 不识别**：`api/core/plugin/backwards_invocation/app.py:80-92` 的 `match app.mode` 只有 `ADVANCED_CHAT`/`WORKFLOW` 两支，`AppMode.AGENT`（`api/models/model.py:381`）落 `case _:` → `ValueError("unexpected app type")`。
   - 两支老路径均为 stub：`invoke_chat_app` / `invoke_workflow_app` raise `NotImplementedError("Workflow engine removed")`（app.py:109、:124）。
   - `/fetch/app/info` 同样不识别 AGENT（else 分支读 legacy `AppModelConfig`，agent 无 → ValueError）。
   - 前端 app-selector 走 console `/apps` 列表（`web/app/components/plugins/plugin-detail-panel/app-selector/index.tsx:54`），大概率不挡 agent apps（**启动时回查**）。
3. **可复用桥材料**：`api/services/agent_service_api_service.py` 的 `create_session()` / `run_blocking()` / `run_streaming()` 已把 Service API chat-messages 接到 Claude SDK runtime，blocking 已聚 text 事件为 answer——反向调用直接复用，不造新链。
4. **返回契约**：handler 以 `convert_to_event_stream`（`api/core/plugin/backwards_invocation/base.py:8`）把返回值包 `{data: ...}` 帧发给 daemon；blocking 返回 `{"answer": ..., "conversation_id": ...}` 即可满足 dify-plugin SDK 的 `app.chat.invoke` 聚合。

## 范围

### 做

- `app.py` `invoke_app` 增加 `AppMode.AGENT` 分支 → 新方法 `invoke_agent_app`：
  - 复用 `AgentServiceApiService`（组装走 `services/agent_runtime_composition.py` 既有 facade helper）；
  - v1 每次 `create_session` 新会话（官方 Slack 插件本就不传 `conversation_id`，语义无回归）；
  - blocking：`run_blocking` → `{"answer": ..., "conversation_id": session_id}`；streaming：`run_streaming` 逐 chunk 透传；
  - `inputs`/`files` v1 忽略并记 log（agent 无 user_input_form）。
- `fetch_app_info` 增加 AGENT 臂，返回最小空参数集 `{"data": {}}`。
- 完成后**恢复「拓展」侧边栏入口**（当前已隐藏，见下"前端入口处置"）。

### 不做（本需求边界）

- `conversation_id` 非空时的会话复用映射（conversation_id → agent session）——v2 议题，需先定映射表归属。
- 复活老 mode（advanced-chat/workflow/agent-chat/completion）的反向调用。
- 插件反向调用的配额计量与 offline login bindings 挂载——按下方决策拍板后列入或排除。

## 决策点（启动前拍板）

1. **配额归属**：插件触发的 agent run 是否计入 `QuotaType`（计哪个类型，还是 v1 不计）。
2. **登录绑定**：run 前不挂 offline login bindings（对齐 trigger 链现状；`_mount_offline_login_bindings` 仅 SERVICE_API scope）。如未来需要"插件触发的 run 代登"，单独立需求。

## 退出条件

- Slack Bot 类 endpoint 插件：建实例时 app-selector 能选中 AgentForge agent，第三方事件后收到该 agent 的 answer（真机验证）。
- `/invoke/app` 对 `AppMode.AGENT` 不再抛 `unexpected app type`（合约测试覆盖）。
- 「拓展」侧边栏入口恢复（revert 关闭入口的提交）。

## 前端入口处置（生命周期）

- **当前状态**：`/integrations/extension` 侧边栏入口已隐藏（`web/app/components/integrations/page.tsx` 过滤掉 `secondaryItems` 中的 extension 项），路由/深链仍可达。
- **恢复方式**：本需求验收后，revert 关闭入口的提交（page.tsx 与 page.spec.tsx 两处），无其他遗留。

## 待核实项（启动时回查）

- Service API controller 构造 `RuntimeRequest` 的 principal 字段语义（EndUser 主体是否直用，或需新建类型）。
- `run_blocking` 聚合后的 dict 形状（answer 字段名以外还有哪些契约字段，是否需要放进返回 Mapping）。
- app-selector 表单对 `scope: chat` 的过滤逻辑是否会把 `AppMode.AGENT` 排除在选项外。
- `convert_to_event_stream` 帧穿过 daemon 后，dify-plugin SDK `app.chat.invoke(blocking)` 期望的字段名（以 SDK 当前版本行为为准）。
