> 状态: 新建 | 严重度: 高 | 日期: 2026-11-03

# 自定义端点（API 扩展）配置面在、执行链未接线：绑定的内容审核静默不生效

## 关联

- 发现于：integrations「拓展 / 自定义端点」端口价值调研（会话内审计，未单独立需求文档）
- 代码位置:
  - 配置面路由: `api/controllers/console/extension.py`（/code-based-extension、/api-based-extension、/api-based-extension/<id>，CRUD 均活着）
  - 扩展点枚举: `api/models/api_based_extension.py:13-17`（`app.external_data_tool.query` / `ping` / `app.moderation.input` / `app.moderation.output`）
  - HTTP 调用器: `api/core/extension/api_based_extension_requestor.py`（SSRF proxy + 60s timeout，除单测外零生产调用方）
  - 老执行链 stub: `api/core/moderation/factory.py`（头注明 "Stub: core.moderation.factory ... The real implementation was removed"，`create()` raise NotImplementedError）
  - 契约字段: `api/models/agent_config_entities.py:574`（`AgentModerationProviderConfig.api_based_extension_id` 已进契约，运行时无人消费）
  - 前端绑定面: `web/app/components/header/account-setting/api-based-extension-page/selector.tsx`（被 `base/features/new-feature-panel/moderation/moderation-setting-modal.tsx` 与老 app `app/configuration/tools/external-data-tool-modal.tsx` 复用）；agent-v2 入口 `web/features/agent-v2/agent-detail/configure/components/orchestrate/advanced/content-moderation.tsx`
  - 本次隐藏入口: `web/app/components/integrations/page.tsx`（侧边栏 `customEndpointItem` 渲染块）

## 现象

用户可在「内容审核」弹窗选择 `API 扩展` 类型、绑定一个已注册的自定义端点并保存成功；
运行时（Claude Agent SDK session）对用户输入的内容审核**完全不执行**——
不调用外部端点、不阻断、无任何告警或日志提示。配置被静默吞掉。

复现：
1. `/integrations/custom-endpoint`（或审核弹窗内「添加」）注册一个 API 端点并 ping 通。
2. agent-v2 配置面板启用内容审核，类型选 API 扩展，绑定该端点，写出 `preset_response`。
3. 向该 agent 发送一条明显命中审核策略的输入。
4. 观察：外部端点零请求，会话正常应答，无任何审核痕迹。

## 根因（定位：已确认）

老 Dify 引擎的内容审核实现（`core/moderation`）在 workflow/agent 老执行链拆除时被整体移除，
现仅存 raise `NotImplementedError` 的 stub；`APIBasedExtensionRequestor` 自此没有任何生产调用方。
新执行层（`core/agent_sdk`，Claude Agent SDK runtime）从未挂接 moderation：
`build_options`（`api/core/agent_sdk/adapters/claude_agent_sdk_runtime.py`）只注册了 `PreToolUse` 的动态工具门 hook，
没有 `UserPromptSubmit` / `Stop` 审核 hook；`config_injection.py` 组装 launch-config 时也不读
`sensitive_word_avoidance` 配置段。契约字段 `api_based_extension_id` 因此从前端写入后悬空，无人消费。

## 影响面

- 平台级：所有租户/所有 agent 的「API 扩展型内容审核」配置静默失效。
- 合规风险：内容审核是安全控制项，用户以为「已开启审核」而实际零拦截——比功能缺失更危险，故定严重度为高。
- 无数据/越权风险：执行链不存在，没有任何外呼发生，端点 `api_key` 未被使用。
- 已绑定 `api_based_extension_id` 的存量配置在修复后应自动生效（契约字段不变，无需迁移）。

## 处置

**已做（本 commit）**：关闭主入口——`/integrations` 侧边栏不再渲染「自定义端点」项
（`web/app/components/integrations/page.tsx`；路由、section、契约、页面组件全部保留，
深链 `/integrations/custom-endpoint` 仍可达）。配套断言更新：
`web/app/components/integrations/__tests__/page.spec.tsx`（侧边栏顺序、入口链接、header 文案计数三处）。

**仍可达的次级入口（记录在案，修复时一并处理）**：
`moderation-setting-modal` 内 `ApiBasedExtensionSelector` 的「管理」「添加」按钮
（`selector.tsx:82-126`），以及老 app configuration 的外部数据工具弹窗。
当前未一并隐藏，因为执行链未接线时绑定/新增端点仅为无效配置、无副作用；
修复后这些入口即恢复正常语义，无需改动。

**修复方向（调研结论，实施另立需求）**：一期只接输入审核——
1. `config_injection.py` 读 `sensitive_word_avoidance`，向 launch-config 注入 moderation 段（tenant 归属校验在 Node 侧做）；
2. Node 侧新增 `moderation_invoker`（仿 `knowledge_invoker.eager` 的 container→Node 回调桥），经 `APIBasedExtensionRequestor` 外呼，端点 `api_key` 不进容器（遵循 RuntimeLaunchRequest 凭证边界）；
3. `build_options` 注册 `UserPromptSubmit` HookMatcher，flagged → `decision:"block"` + `preset_response` 经 `systemMessage` 下发；
4. 输出审核（Stop hook 无法替换文本，需重写回路）与外部数据工具（应由 Tool/MCP 承载）一期不做。
审核服务不可用时的 fail-open / fail-close 策略需在实施 PRD 中拍板（建议 fail-open + 告警）。

**重新打开入口**：执行链接线验收后，恢复 `page.tsx` 中隐藏的 `customEndpointItem` 渲染块
（revert 本 commit 中 `page.tsx` 与 `page.spec.tsx` 的改动即可），并将本文件状态升为「已修复」（附修复 commit）。
