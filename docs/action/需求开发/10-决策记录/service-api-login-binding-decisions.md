# Service API 登录态绑定 — 设计决策记录

> 状态: 已确认 | 日期: 2026-10-31

## 关联文档

- 需求来源: [service-api-login-binding](../01-需求池/service-api-login-binding.md)
- PRD: [service-api-login-binding](../02-PRD/service-api-login-binding.md);TRD: [backend](../03-TRD/service-api-login-binding-backend.md)、[frontend](../03-TRD/service-api-login-binding-frontend.md);接口契约/交互流程: 未建(补齐时回链本文件)
- 同源领域: [trigger-login-binding-decisions](./trigger-login-binding-decisions.md)
- 信任边界前置: [agent-service-api-decisions](./agent-service-api-decisions.md)(决策 2)
- 加密对照: [login-state-forward](../02-PRD/login-state-forward.md)、[login-state-exchange-lifecycle](../03-TRD/login-state-exchange-lifecycle.md)

本文件记录 [service-api-login-binding](../01-需求池/service-api-login-binding.md) 的决策。决策按编号排列,后出决策在冲突时优先。

**修订记录(2026-10-31 评审):**
- **决策 2 反转**: 初版"新建 `service_api_login_bindings` 独立表 + 独立 KEK 命名空间"经评审反转为用户侧主张的**统一表**方案——trigger 登录态与 Service API 登录态是同一领域(脱机登录态绑定),`trigger_login_bindings` 重命名为 `offline_login_bindings` 并加 scope 判别;KEK 派生**泛化而非分叉**,不产生第二套 crypto 模块。初版的"约束/salt 污染"论据经检验不成立(见决策 2 论证)。

**修订记录(2026-10-31 二审核对):**
- **决策 4 收缩**: 初版"run 终态后 finally 主动 cleanup"被核对否决——与 trigger 侧早已否决的方案同源(见决策 4)。键生命周期统一为 **TTL-only**,并新增"工具回调同步续期 login_state",顺带修复 trigger 遗留的 login_state 不续期结构缺陷(Service API 的 1200s blocking 默认超时将其放大为必发作)。
- **决策 5 前提修正**: "同 session 串行复写无冲突"不成立——prepare 在 actor gate 之前的 API 线程执行,同 session 并发请求存在 login_state/run_binding 交换复写窗口(旧 token 配新密文 → token_mismatch,commit `d78d2b9b` 同源事故形态)。收敛手段 = 决策 4 的 **prepare 幂等化**。
- **决策 2/6/8 补强**: KEK info 前缀与 AAD 泛化+冻结声明、索引先于列、KEK/AAD 推导读行内 `scope_id`、跨边界契约清单(console `trigger_id` 回填、run_binding `"trigger_id"` 键、两处 scope 谓词)、级联"零新逻辑"措辞与机械改名点清单、eligibility 的 PREVIEW/PUBLISHED 分支明文化。

**修订记录(2026-10-31 新增诉求):**
- **决策 1 扩展**: scope 取值 `'trigger' | 'app'` → `'trigger' | 'service_api' | 'app'`——Service API 与每个 trigger **平行拥有入口专属绑定**(独立捕获/撤销/TTL/过期感知),app 级保留为全部脱机入口共享的兜底层。scope 判别设计天然承载:成本 = 一个枚举值 + Service API prepare 查询一个并集分支;迁移、KEK、级联、badge、过期机制零额外变化。冲突规则泛化为"入口专属级优先于 app 级"(trigger 与 service_api 分属不同 run 候选集,无三方冲突)。

**修订记录(2026-10-31 范围拍板):**
- **决策 1 再反转(app 共享级移出本期)**: scope 取值定稿 = `'trigger' | 'service_api'`;app 共享级(一次授权全入口兜底)**不进入本期**,列入决策 9 后备需求。理由:Service API 已有 `service_api` 专属级后,app 共享级对 Service API 本身无新增价值,其价值仅剩"schedule/webhook/plugin 少配几次"的便利,代价却是**本期唯一会改变存量 trigger 行为的点**(app 级一旦配置,既有 trigger run 无感获得注入)与唯一新增的运行时语义(union + 优先级)。砍掉后:四个入口完全对称、存量 trigger 零行为变更、union 语义不进代码库、回归面缩到"迁移单测 + Service API 新链路"。**后备落地的增量极小**:同表同列放开 `scope='app'` 捕获 + prepare 加并集分支,不欠迁移债。

---

## 决策 1【已定稿,2026-10-31】:绑定粒度 = scope 化,仅入口专属级 `'trigger' | 'service_api'`,无 app 共享级、无 end_user 维度

**选项:**
- A: 仅 App 级`(scope=app)`,既有 trigger 绑定强制迁移为 app 级
- B: `(scope_type, scope_id)` 判别列,入口专属级 + app 共享级,运行时并集查找
- C: 引入 end_user 维度`(tenant, app, end_user, domain)`

**选择:B 收缩为入口专属级;scope 取值 = `'trigger' | 'service_api'`(app 级移出本期,见上方范围拍板)**

**理由:**

1. **既有 trigger 授权语义不可静默扩大**:trigger 级绑定当前只服务自己的 trigger;若强制迁为 app 级(选项 A),同 app 其他 trigger 会**无感获得**该登录态——这是对既有授权的范围扩权,必须保守演进。
2. **四个脱机入口完全对称、各自独立管理**:schedule/webhook/plugin 本就是各自独立的 trigger;Service API 补 `service_api` 值后同样独立(独立捕获/撤销/TTL/过期感知)。本期不引入任何跨入口共享层——每个入口的授权边界恰好是自己的 scope。
3. **C 选项虚构安全边界**:[agent-service-api 决策 2](./agent-service-api-decisions.md) 已定 API Key 是 App 级完全信任边界,`user` 仅用于标识、日志、统计或限流,不作为授权边界。end_user 维度 binding 挡不住持 key 者换一个 `user` 字符串,安全收益是幻觉,配置复杂度却是实打实的。
4. **scope 判别天然承载新值,成本一个枚举值**:表结构(`scope_type` 字符串列)、唯一约束、KEK 泛化、迁移、级联、过期、badge 全部机制与 scope 取值无关;需要变化的只有 Service API 全链路的新增代码与 console 面板(决策 4/8)。app 级若后备落地,同范式放开枚举值即可。

**后果:**
- **无 union 查找、无跨 scope 优先级语义**:每个 run 只查自己入口的 scope,与既有 trigger 查询形态同构。
- 未来新增其他脱机入口或恢复 app 共享级,按同范式加 scope 值 + prepare 并集分支即可,向后兼容。
- 若未来平台引入 end_user 级强隔离(独立于本需求),表结构加列即可,向后兼容。

---

## 决策 2【已反转,2026-10-31】:存储 = 统一表 `offline_login_bindings` + scope 判别;KEK 泛化,零重加密迁移

**初版决策(已反转):** 新建 `service_api_login_bindings` 独立表 + `service-api` 独立 KEK salt,理由为"绑定维度不同,硬塞会污染唯一约束、KEK salt、prepare 查询谓词"。

**评审反转(用户主张,采纳):**

统一表。`trigger_login_bindings` 重命名为 `offline_login_bindings`:

- 加列 `scope_type`(`'trigger' | 'app'`)与 `scope_id`(StringUUID);既有行 backfill:`scope_type='trigger'`、`scope_id = trigger_id`;`trigger_id` 列退役(查询全部走 scope 谓词,涉及 model / crypto service / console controller / eligibility 视图;跨边界契约清单见下方迁移约束第 4 条)。
- 唯一约束重建为 `(tenant_id, scope_type, scope_id, registered_domain)`;`app_id` 列保留(冗余便于 JOIN,app 级行中 `app_id == scope_id`)。
- KEK 派生第二段由"固定 trigger_id"泛化为 `scope_id`:`derive_kek(tenant, scope_id, domain, version)`。**既有行 `scope_id == 原 trigger_id`,盐逐字节不变,`wrapped_capture` 零重加密**。
- **AAD 与 KEK 一并泛化,info 前缀冻结(二审补强)**: `build_aad(tenant, scope_id, domain, version)` 第二段同步泛化,既有行 AAD 逐字节不变、`open_capture` 兼容;HKDF info(`"trigger-login-kek-v"+version`)与 `TRIGGER_LOGIN_KEK_INFO_PREFIX` env 覆盖值**视为冻结契约,迁移中不得顺手改名**——改名即全量既有行 KEK 失效。
- 模型类 `TriggerLoginBinding` → `OfflineLoginBinding`;状态机/过期三要素/审计列等 schema 其余部分不动。

**反转理由(也即初版论据的检验结论):**

1. **领域同一性**:这张表回答的是"该 app(或其 trigger)脱机运行时能否持有某域登录态",与入口无关;按入口拆表是把第一消费者的实现巧合固化为领域边界。
2. **"唯一约束污染"不成立**:维度差异用 `(scope_type, scope_id)` 一个正交判别即可表达,复杂度是一列,不是一张表。
3. **"KEK salt 不同"恰是兼容点而非阻力**:trigger 的 salt 第二段本来就是对象 id,泛化即兼容。
4. **"查询谓词污染"不成立**:trigger 的 prepare 查询从 `WHERE trigger_id=T` 变为 `WHERE scope 判别`,是一行过滤条件的复杂度。
5. **双表真实代价**:KEK 派生、forward/exchange sink、状态机、登出级联、badge、eligibility 全部机制双份维护;且同 app 多入口对同域同 cookie 需 N 次捕获 N 个过期 N 处 badge——运营上不可理喻。
6. **时机成本**:trigger 表 2026-10-25 刚上线([migration](../../../api/migrations/versions/2026_10_25_1200-20261025trlgb_add_trigger_login_bindings.py)),现在 rename+加列是最低点成本;两张表都投产后再合并才是迁移地狱。

**迁移约束(TRD 必须逐项落实):**

- 迁移正确性单测:随机抽样既有行,迁移后 `derive_kek(tenant, scope_id, domain, version)` + `open_capture` 结果与迁移前逐字节一致。
- 部署顺序:先上"双读/双写兼容代码"(新代码同时识别旧表名),再跑 migration;或停机窗口内原子切换,由发布文档拍板。
- `tenant_capture_version` 语义不变(KEK 轮换用)。
- **索引先于列(二审补强)**: 先 DROP `idx_trigger_login_binding_tenant_trigger`(依赖将删的 `trigger_id` 列)再删列;唯一约束 `unique_trigger_login_binding` 重建与新的 `(tenant_id, scope_type, scope_id)` 复合索引在同一 migration 内完成。
- **KEK/AAD 推导一律读行内值(二审补强)**: 运行时(含 `prepare_for_run`)推导第二段必须用查询返回行的 `locked.scope_id`,**禁止用调用方入参**——union 查询下入参 trigger_id 与命中行 scope 可能不一致,混用即打开错误密钥。
- **跨边界契约护栏(二审核对产物,TRD 逐项回表)**:
  - Console API 响应 JSON 的 `trigger_id` 字段保留,对 `scope='trigger'` 行以 `scope_id` 值回填(web 侧 `types.ts` 契约不变、前端零改动;app 面板行另携 `scope_type`/`scope_id`);
  - run_binding JSON value 的 `"trigger_id"` 键在 trigger 态 value 中保留(跨进程带内契约;service_api 态 value 另加 `"app_id"`,见决策 5);
  - 既有 trigger 面板两处查询必须加 `scope_type='trigger'` 谓词:[trigger_login_binding_service.py:850-856](../../../api/services/trigger/trigger_login_binding_service.py) `list_bindings_by_trigger` 与 :1384-1388 `_find_binding_by_domain`,防 app-scope 行混入 trigger 面板。

---

## 决策 3:明文进入 binding = 沿用 forward / exchange 双轨

**决策:** 完全沿用 [trigger-login-binding 决策 2 与 5.5](./trigger-login-binding-decisions.md):

- `x-login-forward`:console 请求 `Cookie:` 头读出声明指定 cookie,直接落库,不调目标站(适用于共根域 SSO cookie)。
- `x-login-exchange`:复用 `perform_login_exchange` + trigger 侧已完成的 `compute_captures + sink` 解耦,sink 落统一表。
- 捕获归属 `account_id` = 发起配置的 console 操作者;**运行时 actor 不变**(`service_end_user`,[completion.py:99-110](../../../api/controllers/service_api/app/completion.py))。
- 原始凭证绝不落库;明文只在创建/重捕获/prepare 三环节内存存活。

**锚点:**
- TTL 优先级四档与兜底:[login_forward_lifecycle.py](../../../api/core/tools/utils/login_forward_lifecycle.py) `_resolve_item_expires_at`
- sink 参数化现状(TRD 阶段回查):[login_forward_lifecycle.py](../../../api/core/tools/utils/login_forward_lifecycle.py) `perform_login_exchange`

---

## 决策 4【二审修订,2026-10-31】:运行时取用 = 服务层 prepare(TTL-only 键生命周期)+ union 查找,不改回放主流程

**选项:**
- R1: controller(`ChatApi.post`)里显式调 prepare
- R2: `AgentServiceApiService` 执行路径内部注入 prepare(streaming/blocking 共用点)
- R3: 改 `http_surface._attach_login_forward_context` 在拿不到 run_binding 时回查 PG

**选择:R2**(理由同 trigger 决策 3 移植 + 下述 Service API 特有点)

**prepare 语义:**

- **Service API run**:查 `scope='service_api' AND scope_id=app_id AND domain ∈ 已绑定域`——Service API 的入口专属 scope(决策 1),与既有 trigger 查询形态同构,**无 union**。
- **trigger run**:查 `{scope='trigger', scope_id=trigger_id}`——`SystemTriggeredSessionService._prepare_login_binding` 的查表谓词仅随列退役从 `trigger_id=` 等值改写为 `scope_type='trigger' AND scope_id=`,**语义零变化,存量 trigger 零行为变更**。
- 判活双保险(`binding.status == ACTIVE AND effective_expires_at > now AND account.status == ACTIVE`)、行锁、单 run 共享 `run_user_token`、`last_used_at` 审计、[trigger_login_binding_crypto_service.py:129](../../../api/services/trigger/trigger_login_binding_crypto_service.py) `prepare_for_run` 的 skipped 语义全部平移(服务更名泛化为 `offline_login_binding_crypto_service`)。
- **prepare 幂等化(二审新增,收敛决策 5 的同 session 并发竞态)**: 同名 session 命名空间内键已存在且未过期、且 `run_binding.items_by_domain` 的域集合与该 scope 当前判活通过 binding 的域集合一致时,**复用既有 `run_user_token`,仅续 TTL,不重写键**;仅"首次注入 / 键过期重建"两种情形产生新 token。

**键生命周期 = TTL-only(初版"finally 主动 cleanup"被否决):**

初版方案——"cleanup 在 run 终态后的 `finally`(streaming 侧与 `lease.release()`、`execution.close()` 同级;blocking 侧含 `_stop_timed_out_run` 超时路径)"——经核对不成立:

1. **`execution.close()` 只断开本地读取,不终止底层 run**([node_session_gateway.py:332-348](../../../api/core/agent_sdk/adapters/node_session_gateway.py)): SSE 断连时 GeneratorExit 传播进 `stream()` 的 finally,此刻底层 run 可能仍在执行工具调用;在 finally 删键即抽走在跑 run 的 `run_binding` / `login_state`。
2. **streaming 无心跳**: 断连要等下个事件写失败才被发现,finally 触发时延不可预测,API 侧根本没有可靠的"run 终态"时点。
3. **trigger 侧早已否决同一方案**: [trigger_login_binding_crypto_service.py:12-16](../../../api/services/trigger/trigger_login_binding_crypto_service.py) 声明 `cleanup_run_scoped_keys` 当前无调用方;[system_triggered_session_service.py:323-325](../../../api/services/system_triggered_session_service.py) 注释明确"run-scoped 键改为 TTL 自然过期,bridge 不再主动删键:先收尾的 run 删键会让仍在排队的 run 拿不到注入"。本需求不自造第二条口径。

**落地语义:**

- **不主动删键**: run-scoped Redis 键统一靠 TTL(≤15min)自然过期;streaming / blocking / 断连 / 超时 / 撤单所有场景同一口径,无分支。
- **工具回调同步续期 login_state(顺带修复 trigger 遗留结构缺陷)**: `_attach_login_forward_context` 现只续 run_binding([http_surface.py:826](../../../api/core/agent_sdk/node/http_surface.py)),login_state 无任何 refresh——trigger 默认 600s 超时掩盖了它,而 Service API blocking 默认 1200s、streaming 理论上无界,**login_state 必然先于 run 结束过期、回调解密失败**。本需求在续 run_binding 时同步续同命名空间全部 login_state(域清单经 `login_forward_store.read_login_state_domains` 的 idx 键枚举,逐 domain EXPIRE)。
- 撤销/换绑后已注入 run 的明文最长残留 ≤15min(TTL 兜底),与 trigger 现状同边界。

**其余挂载点语义:**

- prepare 在 `AgentServiceApiService.execute()` 之前(session_id 已知,[agent_service_api_service.py:142-158](../../../api/services/agent_service_api_service.py));**无 cleanup 挂载点**。
- prepare 失败仅记日志不阻塞 run(业务保底契约,同 trigger)。
- controller 保持 thin:[completion.py:488-523](../../../api/controllers/service_api/app/completion.py) 的 agent 分支不感知 binding。

**不选 R3:** 回放链路只依赖 Redis 键存在;R3 会把 PG 依赖引进 Node 侧 HTTP 面,破坏"reader 不变"约束。

---

## 决策 5:run-scoped 命名空间 = Service API 用 session 级,trigger 路径不变

**决策:**

- Service API:`login_state` 的 user 段 = `service_api:{app_id}:{session_id}`,即 `login_state:{tenant}:service_api:{app_id}:{session_id}:{domain}`;`run_binding` value 新增 `source: "service_api_login_binding"` + `app_id`,`_attach_login_forward_context` 加最小分支映射 `effective_user_id`(session_id 取自请求路径参数)。
- **命名空间跟随运行入口,不跟随 binding scope**:本期每个 run 只能命中自己入口 scope 的 binding,该条是口径声明——scope 只决定"查哪条",不决定"写哪去";若后备引入 app 共享级,Service API run 无论命中 `service_api` 级还是 `app` 级 binding 都写 `service_api:{app}:{session}`。
- trigger 路径命名空间(`trigger:{trigger_id}`)与 advisory lock 完全不动。
- **PG 存储统一 ≠ Redis 值形态统一**:`run_binding.source` 保留 `trigger_login_binding` / `service_api_login_binding` 两个字符串,仅作 `_attach_login_forward_context` 的命名空间分派标签——reader 分发逻辑按 surface 区分是真实需求,不强行合一。
- TTL:`min(RUN_BINDING_MAX_TTL_SECONDS=15min, effective_expires_at - now)` 沿用。

**理由:**

1. **trigger 的"trigger 级命名空间 + PG advisory lock"不适用于 Service API**:加锁是因为同 trigger 并发 run 互踩同一命名空间([system_triggered_session_service.py:420-427](../../../api/services/system_triggered_session_service.py));Service API 同 app 并发 run 是常态,app 级锁会把吞吐打回单线。
2. **session 级隔离消除"异 session 互踩"**:run_binding 本就按 session 分键([login_forward_store.py:47](../../../api/core/tools/utils/login_forward_store.py));login_state 加 session 段后,不同 session 的 run 互不影响——这一层是结构性隔离,无需任何锁。
3. **同 session 并发复写竞态不在结构上免疫(二审修正原论断)**:run 体经 session_actor start_gate 串行是真实的([session_actor.py:275-321](../../../api/core/agent_sdk/application/runner/session_actor.py)),但 prepare 发生在 API 线程、进 runner 排队区之前——同 session 两个并发请求中,B 的 prepare 在被 gate 挡住之前即完成复写;"先写 login_state、后写 run_binding"的交换窗口内,A 在跑 run 的工具回调可读到旧 token 配新密文 → token_mismatch(与 commit `d78d2b9b` 修过的既有事故同形态)。**收敛手段 = 决策 4 的 prepare 幂等化**:键新鲜则复用 token 仅续 TTL,窗口塌缩为"首次注入 / 键过期重建",残余窗口与 trigger 现网同语义,不再引锁。
4. **代价可忽略**:每 run 一次解 KEK + AES-GCM 写键。

**锚点:**
- 分支点:[http_surface.py:846-855](../../../api/core/agent_sdk/node/http_surface.py)
- run_binding value 形态参照:[trigger_login_binding_crypto_service.py:295-326](../../../api/services/trigger/trigger_login_binding_crypto_service.py) `_write_trigger_run_binding`

---

## 决策 6:撤销、级联与判活 = 沿用 trigger 决策 3(双保险)与决策 6(状态机)

**决策:**

- 状态机单向 `active → revoked / expired`,撤销原因枚举沿用。
- `AccountService.logout` 级联语义**零新逻辑**:级联 WHERE 只含 account_id + status([trigger_login_binding_revoke_tasks.py:47-101](../../../api/tasks/trigger_login_binding_revoke_tasks.py)),scope 无关,统一表后一次级联天然覆盖全部 scope;账号 INACTIVE 由 prepare 双保险判活兜住。("无需扩展"仅指语义——模型重命名后仍有机械改名点:task 文件/函数名、Celery 注册串([ext_celery.py:168](../../../api/extensions/ext_celery.py))、模型 import;该 task L96-101 的重复 except 死代码顺手清理。)
- 撤销不影响在跑 run:明文已换 `run_user_token`,既有 run 用到键 TTL(≤15min)到期自然消亡(键生命周期见决策 4;初稿"run 结束 DEL"表述随主动 cleanup 一并退场)。

---

## 决策 7:过期模型与感知 = 沿用三层 min + TTL_CAP 90d + console badge,第一期无主动通知

**决策:** 完全沿用 [trigger-login-binding 决策 4 与 5](./trigger-login-binding-decisions.md):

- `effective_expires_at = min(item_expires_at, user_computed, now + TTL_CAP)`;用户策略 `follow_cookie`/`custom_days`;`custom_days` 之外的策略列必须为 NULL。
- 平台硬上限 env 复用 `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS`(默认 90d)——**不新增 env**:统一表后"按 scope 分开控上限"是多余的精细度,一个平台上限即可。
- 过期感知:console badge 四色,挂在"登录态管理"面板;第一期无任何主动提醒。

---

## 决策 8:Console 入口与资格视图

**决策:**

- 前端入口:Agent 详情 → access → `ServiceApiAccessCard` 新增"登录态管理"按钮 + Modal,[service-api-access-card.tsx:20](../../../web/features/agent-v2/agent-detail/access/components/service-api-access-card.tsx)。该卡片已有 API Key 管理的同款先例(`AgentApiKeyModal`),交互范式直接平移。Modal 管理 `scope='service_api'` 的行(独立捕获/撤销/TTL/badge);app 共享级移出本期后,v1 无第二分区。
- 资格清单(eligibility):service_api-scope 按 agent **published 配置**关联工具集中声明 `x-login-*` 的 `(tool, domain)` 派生——登录态服务线上调用,与运行时实际工具集对齐。**trigger-scope 视图维持既有 PREVIEW 语义不动**:[trigger_login_binding_service.py:1413](../../../api/services/trigger/trigger_login_binding_service.py) `_list_provider_declarations` 硬编码 PREVIEW(未发布 agent 配置期可用),本需求不改该既有行为;同一枚举函数按 scope 分支取配置集(draft/published 参数化签名由 TRD 定)。"trigger 视图不变"同时要求查询谓词加 scope 过滤,防 app 行混入。
- API surface:console 命名空间新增 resource(如 `/console/api/apps/<app_id>/offline-login-bindings[/*]`),鉴权归属 App 管理权限;**不经 Service API 暴露任何 binding 字段**;既有 trigger binding console API 的 URL 与响应契约不变(内部查询改 scope 谓词)。
- **本期不做** trigger 面板与新面板的 UX 合一;两张皮共存,数据同表。

---

## 决策 9:本期不做(边界枚举)

- **app 共享级绑定**(`scope='app'`,一次授权全部脱机入口兜底)——范围拍板移出本期(见决策 1)。后备落地为纯增量:同表同列放开枚举值 + prepare 加并集分支 + console 加分区;届时需要重新引入"入口专属级优先"的 union 语义与双绑冲突测试矩阵。
- end_user 级绑定/隔离(决策 1)
- end_user 自助捕获端点(客户端经 Service API 上传 cookie)——后续需求单独评估
- 主动到期提醒(邮件/站内/Celery beat)
- Console trigger/app 两面板的 UX 合一(数据已同表,交互合一是后续 UX 优化)
- 重构 `login_forward_store.py` / `login_forward_crypto.py` 用户态路径
- trigger 路径的命名空间与 advisory lock 改造(不动)
- 配额、billing、跨 App 共享 binding
- Preview 面(Preview 已由 web 用户态 login-state-forward 覆盖,用户在场,无脱机需求)

---

## 后果汇总

**正面:**
- "脱机登录态绑定"收敛为单一领域:一套表、一套 KEK、一套捕获/判活/撤销/过期机制,Service API 与触发器共享;四个脱机入口各自独立管理,互不干扰。
- **存量 trigger 零行为变更**:无 union、无共享层注入,既有 trigger run 的注入来源与优先级与今天完全一致(仅剩迁移与机械改名)。
- 加密命名空间仍三级隔离:用户态(userToken)↔ 触发器态(`trigger:`)↔ Service API 态(`service_api:`)运行时互不互踢。
- 无第二套 crypto 模块(初版 ADR 的负面结论随反转消失)。
- 顺带修复 trigger 遗留的 login_state 不续期结构缺陷(决策 4)——在 trigger 的 600s 默认超时下不发作,在 Service API 的 1200s blocking 默认下被放大为必发作。

**负面/风险:**
- 统一表使"既发 trigger 授权"与"新 app 授权"共享存储,迁移正确性成为一次性高杠杆风险(决策 2 迁移约束兜底)。
- App Key 泄漏 + Service API 登录态的组合暴露面随专属绑定增大(既有信任模型的如实放大,非新增边界);缓解:域 allowlist + SSRF 防护不变,badge 提醒最小化授权域。
- 主动 cleanup 退场(TTL-only)后,撤销/换绑已注入 run 的明文最长残留 ≤15min(与 trigger 现状同边界);换来的是 streaming 断连不确定性下绝不抽走在跑 run 的注入。
- 同 session 并发 prepare 的残余交换窗口("首次注入 / 键过期重建"瞬间)仍存在 token_mismatch 概率,与 trigger 现网同语义,接受。

---

## 附注:二审核对顺带的既有仓库小债务(不阻塞本需求)

- `cleanup_run_scoped_keys`([trigger_login_binding_crypto_service.py:347](../../../api/services/trigger/trigger_login_binding_crypto_service.py))自 trigger-session-continuity 窄锁修订后**无调用方**;TRD 阶段决定删除,或按 scope 泛化 user_id_segment 保留。
- [trigger_login_crypto.py:11](../../../api/core/tools/utils/trigger_login_crypto.py) docstring 将 AAD 描述为带 `trigger:` 前缀,与实际实现(裸 trigger_id 拼接)不符,迁移时顺手修正。
- [trigger_login_binding_revoke_tasks.py:96-101](../../../api/tasks/trigger_login_binding_revoke_tasks.py) 重复 except 块为死代码,改名时顺手清理。
