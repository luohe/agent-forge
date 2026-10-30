> 状态: 已确认 | 日期: 2026-10-24
> 修订: 2026-10-28(T1/T2 验收)— T1 并发窄锁模型已验收(commit e1b56b2d);T2 失联降级实测修订:删 transcript/伪 session_id 由 runner 探针静默同 id 重建(run succeeded,断点 transcript `parentUuid=null`),不再触发 bridge 新建;§2.2 已按实测改写。另:`resume_attempted`/`resume_outcome` 归因列已于 2026-10-28 删除(commit abb5ff76),§1.3 / §2.1 中 resume_* 期望随之作废,断言改看 Log 终态 status/session_id 与 transcript,见 [决策 13 修订](../10-决策记录/trigger-session-continuity-decisions.md#决策-13p1-验收必须可测试降级路径用伪-session-id-或-transcript-删除)。
> 修订: 2026-10-28(现场验收 T1–T4 全过)— T1 并发 5 发同 key:5/5 succeeded、同 session、零幻影、actor 严格 FIFO(复测两轮);T2 失联降级:同 id 重建 + `parentUuid=null` 断点(复测一轮);T3 mode=每次新对话:两发 key=NULL、各自新 session;T4 mode=同一对话(trigger 主线,window=120s):两发 key=`trigger:<id>`、同 session、第二发 resume 续上文(实测暗号续接 banana42)。P1 验收标准 §8 第 1/4/5/6 条现场达标。
> 修订: 2026-10-30(schedule 会话策略 E2E,E3/E4 达成)— beat 真链路驱动(ENABLE_WORKFLOW_SCHEDULE_POLLER,1min 轮询):测试001(测试流程4)临时改 cron=每分钟。同一对话(mode=trigger,window=120s):A1 16:39:15/A2 16:40:15 同 key=`trigger:<id>`、同 session(transcript 单根续接);A3 +11min 窗口外:同 key、新 session(窗口降级为新建,不跨窗 resume)。每次新对话(mode=NULL):B1/B2 key=NULL、各自新 session。5 发全 succeeded;beat 扫描→cron 重算→dispatch→bridge 全链路首次实测通过。测试后已恢复原 cron/next_run/mode/window。
> 修订: 2026-10-29(plugin 自治锚点 E2E 全绿,jdme-trigger 合成事件)— 决策 9 US 落地验收:锚点矩阵 4/4 —— 同群连发两条同 key=`{provider}::{trigger_id}::jdme:group:g-e2e-001` 同 session(transcript 单根、两轮齐,续接成立),跨群 `g-e2e-002` 独立 session(分线),单聊 `jdme:dm:alice` 独立线;`__conversation__` reserved 变量零残留;清理临时调试代码后回归通过(同 session 续跑)。期间实测发现 Go daemon 丢弃响应顶层 conversation 字段,兜底方案见 [决策 16](../10-决策记录/trigger-session-continuity-decisions.md#决策-16daemon-丢弃-conversation-顶层字段锚点经-reserved-变量-__conversation__-代传),平台侧 commit `c55d1933`。E1 用例达成。另:按用户验收要求落地 [决策 17](../10-决策记录/trigger-session-continuity-decisions.md#决策-17插件事件正文经-reserved-变量-__event_text__-拼接提示词模板保持纯指令文本)(`__event_text__` 事件正文拼接),回归实测——纯指令模板下 agent 收到"指令+事件正文"完整文本并精确解析(此前只会泛答);同群"塞暗号 nebula77→问暗号"两轮,agent 跨消息记忆答出暗号(续接+正文双实证)。单测 10/10(`api/tests/unit_tests/tasks/test_trigger_processing_tasks.py`)。

# 测试验收:trigger-session-continuity

# 测试验收:trigger-session-continuity

P1 验收必须通过以下全部用例;每条用例必须可确定性复现。

## 1. 单元测试

### 1.1 ConversationKeyResolver

| # | 用例 | 输入 | 期望 |
|---|---|---|---|
| U1.1.1 | plugin 优先 | plugin_response.conversation.key="jdme:g:1", provider="jdme", trigger.mode="extract", extractor 配了 sources | `"jdme::jdme:g:1"` (provider 前缀) |
| U1.1.2 | plugin 未返回,走 extractor | plugin_response.conversation=None, webhook extractor 配 source body.ticket_id, webhook_data.body={"ticket":{"id":42}} | `"webhook:{trigger_id}:42"` |
| U1.1.3 | extractor 全部落空, fallback=trigger | sources body 取不到, fallback="trigger" | `f"trigger:{trigger_id}"` |
| U1.1.4 | extractor 全部落空, fallback=none | sources 全部 null, fallback="none" | `None` |
| U1.1.5 | mode="trigger",无其它来源 | trigger.mode="trigger" | `f"trigger:{trigger_id}"` |
| U1.1.6 | mode=None (存量) | trigger 所有 conversation_*=None | `None` |
| U1.1.7 | extractor 取到 object | source body 取出 dict | 视为落空,继续下一个 source |
| U1.1.8 | extractor 取到空字符串 | source 取出 "" | 视为落空,继续下一个 source |

### 1.2 facade.find_session_by_conversation_key

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.2.1 | 命中最近一条 | Log 中有 (trigger_id, conversation_key=X, status=succeeded, finished_at=5min ago) | 返回 session_id |
| U1.2.2 | 窗口过滤 | Log 中 succeeded 但 finished_at=40min ago, within=30min | 返回 None |
| U1.2.3 | status 过滤 | Log 中只有 failed 行 | 返回 None |
| U1.2.4 | conversation_key 不匹配 | Log 中是 key=Y,查询 key=X | 返回 None |
| U1.2.5 | scope_id 不匹配 | Log 中是 trigger_A,查询 trigger_B | 返回 None |
| U1.2.6 | tenant 隔离 | Log 在 tenant_1,查询 tenant_2 | 返回 None |
| U1.2.7 | 多条同 key,取最新 | Log 中有 finished_at=5min/10min/15min 三条 | 返回 5min 那条的 session_id |

### 1.3 bridge(SystemTriggeredSessionService.run)

| # | 用例 | setup | 期望 |
|---|---|---|---|
| U1.3.1 | conversation_key=None | 无任何配置 | Log.resume_attempted=False, resume_outcome=`failed_no_hint` |
| U1.3.2 | 反查→None | facade mock 返回 None | resume_outcome=`failed_conversation_not_found` |
| U1.3.3 | 反查→sid,resume 成功 | facade mock 返回 sid, execute_run 正常 | resume_outcome=`success` |
| U1.3.4 | 反查→sid,SessionNotFound | execute_run 抛 SessionNotFoundError | resume_outcome=`failed_session_not_found`,且调用了 create_session |
| U1.3.5 | 反查→sid,CLI resume 真报错(mock TranscriptMissing 类 AgentServiceRunError) | execute_run 抛 resume 类错误(mock;探针静默降格的存在使该路径集成不可复现,见决策 13 修订) | bridge 在**新 session id** 上重新 prepare+inject+execute,终态按第二次结果落 Log(归因列已删,断言看 status/session_id) |
| U1.3.6 | 反查→sid,其它 runtime 异常 | execute_run 抛未知异常 | resume_outcome=`failed_runtime_error`,异常上抛 |
| U1.3.7 | advisory lock 串行化 | 并发 2 个 run 同 trigger_id,单测 mock lock | 两个调用串行,日志中第二个能看到第一个的 Log |

## 2. 集成测试

需要真实 PG + 真实 runtime(或 stub)。

### 2.1 数据流端到端

| # | 用例 | 步骤 | 期望 |
|---|---|---|---|
| I2.1.1 | schedule 触发首次 | 创建一个 schedule trigger, mode="trigger", 跑一次 | Log: conversation_key=`trigger:<id>`, resume_attempted=True, resume_outcome=`failed_conversation_not_found`(因首次无上次) |
| I2.1.2 | schedule 触发第二次(立即) | 在 30s 内再触发一次 | resume_outcome=`success`(同 instance 内存活) |
| I2.1.3 | schedule 触发第二次(超窗) | mock 时间 +31 min,再触发 | resume_outcome=`failed_timeout_window` |
| I2.1.4 | webhook 触发,extractor 命中 | 配 extractor.body=actor.id,POST body={"actor":{"id":42}} | conversation_key 以 "42" 结尾;后续同 body.actor.id 的 POST 续跑 |
| I2.1.5 | webhook 触发,extractor 落空 | POST body 缺少 actor.id 字段 | fallback "none" → conversation_key=None,每次新建 |
| I2.1.6 | plugin 触发,conversation 提供 | stub TriggerInvokeEventResponse(conversation.key="jdme:g:1") | Log.conversation_key 以 provider 名前缀开头 |
| I2.1.7 | plugin 触发,conversation 缺省 | stub 不返回 conversation | 走 webhook extractor 或兜底 |

### 2.2 失败降级确定性

| # | 用例 | 方法 | 期望(2026-10-28 T2 实测修订) |
|---|---|---|---|
| I2.2.1 | 伪 session_id → 静默同 id 重建 | 直接 INSERT Log 一条 succeeded 行,session_id="00000000-0000-0000-0000-000000000000";同 trigger 触发 | runner 探针查无 → 同 session_id 全新 create,run succeeded;新 transcript 首条 `parentUuid=null` |
| I2.2.2 | 删除 transcript → 静默同 id 重建(T2 已实测通过) | 先成功跑一次拿到 session_x;重启容器清内存 actor;手工删除 session_x 的 transcript jsonl;再触发 | 同上:run succeeded 于 session_x,transcript 重写且首条 `parentUuid=null`,retry 0、无 error(实测证据见决策 13 修订) |
| I2.2.3 | 超窗 → 反查返回 None → 新建 session | mock 时间 (+35min) 或调短 continuity_window_seconds | facade 反查被时间窗截断 → Log 锚新 session_id |
| I2.2.4 | CLI resume 真报错 → bridge 新建 | 集成不可确定性复现(探针先行降格,见决策 13 修订);由单测 U1.3.5 mock 覆盖 | bridge 在新 session id 上重跑并落终态 |

注意:**不**用 idle_reclaim=1s 的 timing 测试(CI flaky)。

### 2.3 并发 advisory lock

| # | 用例 | 期望 |
|---|---|---|
| I2.3.1 | 5 个并发同 trigger 触发 | Log 严格 5 条,conversation_key 一致,所有 resume 序列化执行 |
| I2.3.2 | 并发 + 一个失败 | 失败的不影响后续的 advisory lock 顺序 |

### 2.4 兼容性

| # | 用例 | 期望 |
|---|---|---|
| I2.4.1 | 存量 trigger 升级后跑一次 | conversation_key_mode=NULL → 每次新建;新列字段默认值生效 |
| I2.4.2 | 存量插件不返回 conversation | resolver 兜底 None,流程不变 |
| I2.4.3 | 存量 webhook trigger,extractor 字段为空 | conversation_key_extractor=NULL → 每次新建 |

## 3. 端到端用例

| # | 场景 | 验收点 |
|---|---|---|
| E1 | 京 me 群机器人(2026-10-29 已实测,合成事件) | 插件锚点 auto 模式实测:群→`jdme:group:<gid>`、单聊→`jdme:dm:<pin>`;群连发续跑同 session、跨群/单聊各自分线(见顶部 2026-10-29 修订记录);真京ME 推送回验待内网回调地址就绪 |
| E2 | 工单 webhook by ticket_id | 不同 ticket 进不同 conversation_key;同一 ticket 多次回调续跑 |
| E3 | 每日巡检 schedule 主线(2026-10-30 已实测,分钟级 cron 等效) | 窗口内连发同 key=`trigger:<id>` 同 session(transcript 单根);窗口外同 key 新建(降级)——见顶部 2026-10-30 修订记录;跨日 resume 行为同一实现路径 |
| E4 | 简单 schedule "每次新对话"(2026-10-30 已实测) | Log.conversation_key=None,两发各自新 session |

## 4. 性能预算

| 指标 | 目标 | 测量 |
|---|---|---|
| `find_session_by_conversation_key` P95 | < 20ms | PG query log |
| advisory lock 等待 P95 | < 100ms(同 trigger,QPS 1 下) | log middleware |
| Log insert 增量成本 | < 5ms(仅三列) | PG query log |

## 5. 安全回归

| # | 检查 |
|---|---|
| S1 | 跨 tenant 反查不出数据(单元测试) |
| S2 | 跨 app_id 反查不出数据(单元测试) |
| S3 | conversation_key 不透传到 prompt(检查 RuntimeInput.text) |
| S4 | webhook extractor 拒绝 lambda / .raw SQL(仅 jsonpath) |

## 6. 关联文档

- PRD: [trigger-session-continuity](../02-PRD/trigger-session-continuity.md)
- TRD: [trigger-session-continuity](../03-TRD/trigger-session-continuity.md)
- 接口契约: [trigger-session-continuity](../05-接口与数据契约/trigger-session-continuity.md)
- 任务拆解: [trigger-session-continuity](../07-任务拆解与排期/trigger-session-continuity.md)
