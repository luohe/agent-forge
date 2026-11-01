# Service API 登录态绑定 — 测试验收

> 状态: 已完成 | 日期: 2026-11-01

## 关联文档

- 需求来源: [service-api-login-binding](../01-需求池/service-api-login-binding.md)
- PRD: [service-api-login-binding](../02-PRD/service-api-login-binding.md)(验收矩阵以 §7 为准)
- 决策记录: [service-api-login-binding-decisions](../10-决策记录/service-api-login-binding-decisions.md)
- 后端 TRD: [service-api-login-binding-backend](../03-TRD/service-api-login-binding-backend.md)
- 前端 TRD: [service-api-login-binding-frontend](../03-TRD/service-api-login-binding-frontend.md)
- 接口契约: [service-api-login-binding](../05-接口与数据契约/service-api-login-binding.md)
- 交互与流程: [service-api-login-binding](../06-交互与流程/service-api-login-binding.md)

## 环境与方法

- 分支 `feat/service-api-login-binding`;里程碑 commit:M1 `3384d0ee` → M2 后端 `668e7aae` → M3 `e650e2b3`(配套 userToken.source `046b2d36`)→ M2 前端 `3ccd0108`。
- 本机链路:API `:5001`、agent-node `:8100`、celery worker;PG `dify-db_postgres-1`、Redis `dify-redis-1`(键在 db0)。
- 被测对象:app `4a368af5-9843-4a74-9d4c-bfe6bdd6e469`(测试流程4)on tenant `ed91fcc4-3217-43f7-b6c7-46a48155172d`;绑定 two 条:`8855fc73-4c70-4a3d-a674-d6c5b2041d09`(jd.com,ap 链,直传 cookie)、`903cca31-0ebc-42b1-8b97-d534f76f48e3`(imdada.cn,dauth 交换链);Service API token `app-uUx…`。
- 方法:PRD §7 仍以单测/套件为主源,辅以真机 E2E(Service API blocking/streaming、bridge exchange/forward)、PG/Redis 结构实证、日志审计;凡是在本机做过的实测都附时间锚点。

## 验收矩阵(PRD §7,M/A/R/C/G)

### M — 迁移与门禁

| AC | 结果 | 证据 |
|---|---|---|
| `scope_type/scope_id/tenant_capture_version` 列 + 版本默认 1 | ✅ | PG `\d offline_login_bindings`:三列 not null,`tenant_capture_version default 1`;migration `20261031offlb`,`down_revision="a7f3c1d95e82"`(2026-10-26 主线 head) |
| 唯一约束 `(tenant_id, scope_type, scope_id, registered_domain)` 生效 | ✅ | PG 约束 `unique_offline_login_binding` 存在;同域重复创建 409 分支有 service 单测覆盖 |
| `idx_offline_login_binding_tenant_scope` 索引 | ✅ | PG 索引实证,四索引命名统一 `idx_offline_login_binding_*` |
| trigger 存量行 backfill 正确 | ✅ | PG:`scope_type=trigger` 8 行、`service_api` 2 行;触发器面板 E2E 持续绿 |
| 既有行零重加密 | ✅ | `test_offline_login_crypto.py` 字节兼容向量锁定;本验收中 service_api 两绑定按行内 scope 推导 KEK/AAD 解密成功 |
| trigger 零行为变更 | ✅ | 后端回归 509 passed;run_binding trigger 态 value 逐字节契约护栏单测冻结 |
| 状态逐行强制 EXPIRED 不存在 | ✅ | PG:`revoked_reason like '%迁移%'` 0 行 |
| 双读窗口演练 | N/A | ADR 决策 2 定原子切换路径,不建设双读 |

### A — 授权面(Console App 级)

| AC | 结果 | 证据 |
|---|---|---|
| published 声明 × 绑定行合流、两步捕获、recapture 三跳、revoke | ✅ | M2 后端 `668e7aae`(单测内)+ 真机两条绑定经 preview→confirm 建立、一次真实 revoke→恢复 |
| 域不在声明内拒单 | ✅ | service 层单测(509 套件内 `test_service_api_scope.py` 等) |
| 过期策略三层 min(policy/90d/相对时长) | ✅ | service 层单测覆盖 |
| scope 隔离:trigger 面板看不到 service_api 行、反之亦然 | ✅ | scope 谓词单测 + `test_service_api_scope.py` |
| badge 四色倒数(绿>24h/黄≤24h/橙≤3h/红≤0/灰撤销) | ✅ | `badge.ts` 阈值与 `eligibility-list/row` spec,vitest 41/41;tsc rc=0、eslint rc=0 |
| 24 locale i18n 同步、孤儿 key 清理 | ✅ | commit `3ccd0108`(34 文件) |

### R — 运行时链路

| AC | 结果 | 证据 |
|---|---|---|
| 双域同 run 同时注入 | ✅ | 日志 `offline_login_binding injected … binding_id=8855fc73 … session_id=bb7000a5 …` 与 `… binding_id=903cca31 …` 同 session 齐发(多处,var sessions) |
| 自动挂载登录态后 run 成功 | ✅ | 09:53 blocking(dify.jd.com checkLoginStatus 200 登录页→已登录);09:57 自动登录 run;streaming 25 SSE 帧 message_end 答案命中"夏志强" |
| 交换链(userToken)目的地正确 | ✅ | 09:45-09:47 exchange → items 标记 userToken,forward `findTransporterAnon?transporterId=8105584` 200(数据源=dauth 交换 cookie);`userToken.source` DSL(`046b2d36`) |
| 目标站 500 = 目标站行为,非登录态丢失 | ✅ | 手动解绑定 cookie 直连 portal:ANON→登录页、OLD/FRESH dauth+`transporterId="test"`→500、`id=1`→200 真实用户"张其烔"——门户对非数字 ID 500 已对照锁定 |
| 同 session 幂等复用不解 KEK | ✅ | 日志 `offline_login_binding idempotent reuse … domains=2`(10:28、11:48 等 3 处);单测断言 `redis.set` 0 次、仅 EXPIRE |
| 域集合漂移回落全量注入 | ✅ | `TestServiceApiIdempotentReuse` 域集合变化 miss → full rewrite |
| login_state 续期(run_binding 续期同步 EXPIRE 命名空间全部 login_state) | ✅ | Redis TTL 实测 `839→793→888` 单调回升 |
| 日志与错误消息不含明文 | ✅ | `TestLoggerSafety` 单测 + 实测:两条绑定解出全部明文值后,api/node 日志**逐值 grep 0 命中**;12 行 `offline_login_binding` 日志黑词(`items=`/`cookie_value=`/`wrapped_capture=`/`kek=`/`user_token=`/`run_user_token=`)0 命中 |
| run 结束不删键(TTL-only,≤15min) | ✅ | 脱机命名空间 `__init__/cleanup` 调用点为 0(代码 grep);run_binding 键静置 20min 后 scan=0 |
| prepare 失败不阻塞 run(仅记日志) | ✅ | `_mount_offline_login_bindings` except→`logger.exception`、撤销场景 skip→WARNING 不中断(11:50:45 锚点) |

### C — 级联与并发

| AC | 结果 | 证据 |
|---|---|---|
| 登出级联同租户跨 scope(trigger+service_api) | ✅ | 级联 task 单测(services/trigger revoke 套件,WHERE 天然全 scope,509 内) |
| 并发 0 `token_mismatch` 硬错误 | ✅ | 本机实测:冷轮全量竞写 8 线程 0 mismatch(PG advisory/行锁串行收口);预热轮(幂等)8/8 同 token 复用 `distinct_tokens=1` |

### G — trigger 现网回归 + seam

| AC | 结果 | 证据 |
|---|---|---|
| trigger 面板/查询/撤销/面板 wire 契约零变化 | ✅ | `test_console_app_trigger.py` 等 509 套件绿;serializer `trigger_id` 键保留回填;前端 trigger 面板目录 0 改动 |
| web 用户态 login-state-forward 老链路 | ✅ | `test_login_forward_*` 套件绿(509 内) |
| run_binding helper seam 单点写 shape、http_surface source 分支 | ✅ | `e650e2b3`:`_write_offline_run_binding` 收敛 value shape;`service_api_login_binding` 分支 `service_api:{app}:{session}` 取自 value 不回查请求;`046b2d36` userToken.source |
| exchange→forward 工具链无缝进 run | ✅ | bridge E2E 实测 + incorrect-uid 负向对照(404/log redirect) |

## 实测记录(关键时间锚点,2026-11-01)

- 09:12–09:17 两条绑定经 preview→confirm 建立(jd.com / imdada.cn)。
- 09:26–09:32 手动解绑定 cookie 直连 portal 对照实验(锁定 transporterId 500 归属目标站)。
- 09:47 双域绑定首次同 run 注入(2 × injected 日志)。
- 09:53 blocking run 200;09:57 自动登录 run;streaming SSE `message_end` 答案命中"夏志强"。
- 10:12–10:28 同 session 幂等复用(`idempotent reuse` 日志)。
- 10:4x–10:5x 绑定撤销 → prepare skipped WARNING → 工具层"登录凭证已失效"(`http_surface.py:687`)→ 恢复 ACTIVE。
- 11:2x–11:50 三轮并发(冷轮×2 + 预热幂等轮)、TTL 续期 839→888。
- 本验收尾声:解绑定明文值逐值扫日志 0 命中、Redis 键自然收口、PG 迁移结构/约束/回填/版本四项实证。

## 结论

PRD §7 M/A/R/C/G 五组 AC 全部通过(M.5 双读按 ADR 决策 2 定 N/A)。已具备发布条件。发布执行按 ADR 决策 2 走"停机窗口内原子切换";监控告警与 Release Note 按 PRD §8 由发布负责人落实。

## 遗留

- 工作区残留 `.debug-req-4708.network-request`(调试期 wire 捕获),不入库,后续手动清理。
- Agent 详情页 access/logs/monitoring 数据源重建属独立需求,不在本验收范围。
