> 状态: 已确认 | 日期: 2026-10-24

# 任务拆解与排期:trigger-session-continuity

## 总览

| Phase | 范围 | 预估工期 | 依赖 |
|---|---|---|---|
| P1 | 机制层:ConversationKey/resolver/facade 反查/bridge 调用/审计字段 | 5 个工作日 | 无 |
| P2 | runtime durable resume:`session_store → PG` + bind mount + GC | 独立需求 | 不在本拆解内 |
| P3 | per_event_source 高阶 + chat↔trigger 共享 | 独立需求 | 不在本拆解内 |

P1 进一步拆分为后端 (B)、前端 (F)、测试 (T)、文档 (D) 四线。

---

## P1 任务清单

### 后端 B(3 工作日)

#### B1. Migration + 数据模型(0.5d)

- [ ] B1.1 migration:`app_triggers` 加 `conversation_key_mode`/`conversation_key_extractor`/`continuity_window_seconds` 三列
- [ ] B1.2 migration:`workflow_trigger_logs` 加 `conversation_key`/`resume_attempted`/`resume_outcome` 三列 + 反查索引
- [ ] B1.3 `api/models/trigger.py` 更新 `AppTrigger` 和 `WorkflowTriggerLog` 实体字段
- [ ] B1.4 验证 migration up/down 都可执行

#### B2. Plugin 协议扩展(0.5d)

- [ ] B2.1 `api/core/plugin/entities/request.py` 新增 `TriggerConversation` 模型
- [ ] B2.2 `TriggerInvokeEventResponse` 新增 `conversation: TriggerConversation | None` 字段
- [ ] B2.3 单元测试:旧插件响应(无 conversation)兼容;新插件响应 conversation 解析成功

#### B3. ConversationKeyResolver(0.5d)

- [ ] B3.1 新模块 `api/services/conversation_key_resolver.py`
- [ ] B3.2 实现 plugin 来源(provider 前缀 namespacing)
- [ ] B3.3 实现 webhook extractor(jsonpath chain + fallback)
- [ ] B3.4 实现 trigger 主线模式
- [ ] B3.5 单元测试:四个分支优先序、provider 前缀、extractor fallback、空值兜底

#### B4. facade.find_session_by_conversation_key(0.5d)

- [ ] B4.1 `api/services/agent_session_runtime_facade.py` 新增方法
- [ ] B4.2 P1 实现读 `WorkflowTriggerLog`(按 trigger_id/conversation_key/status/finished_at)
- [ ] B4.3 单元测试:窗口过滤、status 过滤、conversation_key 匹配、scope_id 匹配
- [ ] B4.4 (可选) 集成测试:真实 PG,验证索引效率

#### B5. bridge + TriggerContext(0.5d)

- [ ] B5.1 `api/services/system_triggered_session_service.py` `TriggerContext` 加 `conversation_key` + `continuity_window_seconds`
- [ ] B5.2 `run()` 方法:advisory lock → 反查 → 决定 session_id → execute_run → 异常归因 → 降级
- [ ] B5.3 PG advisory lock helper(若无,新写 `api/libs/pg_lock.py`)
- [ ] B5.4 单元测试:各种 resume 结果分支(成功、SessionNotFound、TranscriptMissing、超时、并发)
- [ ] B5.5 Log 写入语句补 `conversation_key`/`resume_attempted`/`resume_outcome` 列

#### B6. 三个触发源接入(0.5d)

- [ ] B6.1 `api/tasks/workflow_schedule_tasks.py`:加载 trigger + resolver + 设 TriggerContext.conversation_key
- [ ] B6.2 `api/tasks/webhook_tasks.py`:同上 + webhook_data 透传给 resolver
- [ ] B6.3 `api/tasks/trigger_processing_tasks.py`:同上 + plugin_response.conversation 传给 resolver
- [ ] B6.4 单元测试:三源各自的 resolver 调用一致性

---

### 前端 F(1.5 工作日)

#### F1. trigger-card 配置 UI(1d)

- [ ] F1.1 trigger 配置表单新增"会话策略"区(无线电三选)
- [ ] F1.2 webhook 类型:extractor 编辑子组件(sources 列表 + 顺序调整 + jsonpath 校验)
- [ ] F1.3 plugin 类型:显示"由插件决定"提示,禁用 extractor 编辑
- [ ] F1.4 schedule 类型:仅显示"每次新建 / 同一对话"两档
- [ ] F1.5 "继续窗口"输入(秒,默认 1800)

#### F2. 历史 badge 与降级文案(0.5d)

- [ ] F2.1 trigger 历史列表新增列:resume 徽章、conversation_key 摘要
- [ ] F2.2 降级文案组件,按 resume_outcome 分支显示
- [ ] F2.3 session_id 链接到 Published Session 详情页
- [ ] F2.4 (可选)复制 Log 链接

---

### 测试 T(0.5 工作日)

详见 [08-测试验收/trigger-session-continuity](../08-测试验收/trigger-session-continuity.md)。

- [ ] T1 单元测试套件(resolver/facade/bridge/三源接入)
- [ ] T2 集成测试:workflow_trigger_logs 写入与读取
- [ ] T3 集成测试:advisory lock 并发(同 trigger 5 并发)
- [ ] T4 端到端:schedule/webhook/plugin 三源各跑通一次成功 + 一次失败降级
- [ ] T5 兼容性测试:存量 trigger 行为不变

---

### 文档 D(0 工作日,与各任务并行)

- [ ] D1 本目录全套文档已就位(01/02/03/05/06/07/08/10)
- [ ] D2 08-测试验收文档与实施同步完成

---

## 排期

按工作日(0.5d 粒度)顺序:

| Day | 工作项 |
|---|---|
| D1 am | B1 migration(可并行 F1 启动) |
| D1 pm - D2 am | B2 Plugin 协议扩展 |
| D2 pm | B3 resolver |
| D3 am | B4 facade |
| D3 pm | B5 bridge + advisory lock |
| D4 am | B6 三源接入(同时启动 T 单元测试) |
| D4 pm | F2 历史 badge(F1 接近完成) |
| D5 am | T3/T4 集成测试与端到端 |
| D5 pm | 验收 + 文档同步 + merge 准备 |

**红绿灯**:
- D3 末:后端胶水层连通(resolver + facade + bridge),允许并发 review
- D4 末:前端配置 UI 可用,允许 UX review
- D5 末:P1 上线 candidate

---

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| advisory lock 范围扩大导致同 trigger 并发严重串行 | trigger 吞吐下降 | PRD 显式声明;监控 advisory_lock_wait_time;若实际场景成为瓶颈,P2 引入"conversation_key 维度细粒度锁" |
| `failed_runtime_error` 兜底过多,无法分辨 | 降级文案统一,排错难 | 后端 logger 记录异常 stack,Log error 字段保留细节;前端引导用户复制 Log 链接 |
| runtime 抛的异常类型不固定(SessionNotFound/TranscriptMissing) | bridge 归因不准 | 单元测试模拟各异常类型;初期遇到未识别异常统一打 `failed_runtime_error`,运营中完善映射 |
| TriggerInvokeEventResponse 协议扩展 break 既有插件 | 插件运行失败 | 字段保持 `Optional`,默认值 None;SDK 单元测试覆盖四种状态(老响应/新响应) |
| Frontend extractor 编辑器复杂度高 | 前端 harness 膨胀 | 用现成 `jsonpath-input` 类组件,或 MVP 用 plain-text 输入 + 校验提示,简化 F1.2 |

---

## 依赖

无外部新依赖;plugin 协议扩展**不需要**升级 dify-plugin SDK 版本(向后兼容)。

---

## 关联文档

- 需求池: [trigger-session-continuity](../01-需求池/trigger-session-continuity.md)
- PRD: [trigger-session-continuity](../02-PRD/trigger-session-continuity.md)
- TRD: [trigger-session-continuity](../03-TRD/trigger-session-continuity.md)
- 接口契约: [trigger-session-continuity](../05-接口与数据契约/trigger-session-continuity.md)
- 交互流程: [trigger-session-continuity](../06-交互与流程/trigger-session-continuity.md)
- 测试验收: [trigger-session-continuity](../08-测试验收/trigger-session-continuity.md)
