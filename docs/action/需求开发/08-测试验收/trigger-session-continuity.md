> 状态: 已确认 | 日期: 2026-10-24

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
| U1.3.5 | 反查→sid,TranscriptMissing | execute_run 抛 TranscriptMissingError | resume_outcome=`failed_transcript_missing`,降级新建 |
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

| # | 用例 | 方法 |
|---|---|---|
| I2.2.1 | 伪 session_id 触发 `failed_session_not_found` | 直接 INSERT Log 一条 succeeded 行,session_id="00000000-0000-0000-0000-000000000000";同 trigger 触发,resume 必失败 |
| I2.2.2 | 删除 transcript 触发 `failed_transcript_missing` | 先成功跑一次拿到 session_x;手工删除容器内 session_x 的 transcript 文件;再触发 |
| I2.2.3 | 超窗触发 `failed_timeout_window` | mock 时间 (+35min) 或调短 continuity_window_seconds |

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
| E1 | 京 me 群机器人(待插件改造) | 群内多次 @ 机器人,trigger 历史显示 `✓续跑`(若 idle 内) 或 `⚠降级`;conversation_key 显示 `jdme::<robot>:group:<gid>` |
| E2 | 工单 webhook by ticket_id | 不同 ticket 进不同 conversation_key;同一 ticket 多次回调续跑 |
| E3 | 每日巡检 schedule 主线 | Day 1 → 首次;Day 2 → resume;Day 3 → resume;每次 Log 一致 |
| E4 | 简单 schedule "每次新对话" | Log.conversation_key=None,无 resume 尝试 |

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
