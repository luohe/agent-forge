# Service API 登录态绑定 PRD

> 状态: 已确认 | 日期: 2026-10-31

## 关联文档

- 需求来源: [service-api-login-binding](../01-需求池/service-api-login-binding.md)
- 决策记录: [service-api-login-binding-decisions](../10-决策记录/service-api-login-binding-decisions.md)(9 项决策,本 PRD 的方案依据)
- 同源领域: [trigger-login-binding](./trigger-login-binding.md)(全机制平移来源)
- 信任边界: [agent-service-api](./agent-service-api.md)([决策 2](../10-决策记录/agent-service-api-decisions.md): API Key = App 级完全信任边界)
- 加密与回放机制参照: [login-state-forward](./login-state-forward.md)、[login-state-exchange-lifecycle](../03-TRD/login-state-exchange-lifecycle.md)
- TRD: [service-api-login-binding-backend](../03-TRD/service-api-login-binding-backend.md)、[service-api-login-binding-frontend](../03-TRD/service-api-login-binding-frontend.md)
- 接口与数据契约: [service-api-login-binding](../05-接口与数据契约/service-api-login-binding.md)(M2 console surface)
- 交互与流程: [service-api-login-binding](../06-交互与流程/service-api-login-binding.md)

本文档是需求说明,不是当前代码事实。实现前以代码和测试为准。

## 1. 背景

[agent-service-api](./agent-service-api.md) 已完成:外部系统以 `POST /v1/chat-messages` 调 Agent(streaming SSE / blocking JSON),鉴权链 = App API Key + 请求体 `user` 字符串(→ EndUser 标识,`actor_type="service_end_user"`)。**请求里没有任何凭证字段——Service API 是"用户不在场"的第二条脱机调用面,而登录态注入机制目前只覆盖 web 用户态与三类触发器 task。**

现状实证(锚点见需求池"背景(实证)"):回放链路的唯一数据源是 Redis `run_binding:{tenant}:{session}`,只有 web 用户态入口与 `webhook_tasks` / `workflow_schedule_tasks` / `trigger_processing_tasks` 会写;Service API 路径从不写,`_attach_login_forward_context` 必然拿不到 binding;`http_surface` 的回放分支只识别 `source == "trigger_login_binding"`。**结果:Service API 调声明了 `x-login-*` 的工具必然失败**(目标站返回 401 或匿名态),且当前没有任何配置手段可解。

[trigger-login-binding](./trigger-login-binding.md) 已把同一问题在触发器路径闭环:持久 capture + KEK 加密落表 + task 入口 prepare 注入 + 状态机/过期/级联/badge。本需求承接的领域判断(经两轮评审收敛,见决策记录修订记录):**这是一个领域的第二条入口,不是第二个领域**——同一套存储/加密/捕获/判活/撤销/过期机制,Service API 以入口专属 scope(`service_api`)纳入,与每个 trigger 平行、独立管理。

**做法上的四个硬性前提(平移 trigger PRD,按本期形态调整):**

1. **统一存储、显式判别、零重加密**:`trigger_login_bindings` 改名为 `offline_login_bindings`,加 `scope_type + scope_id` 判别(取值 `'trigger' | 'service_api'`);KEK/AAD 派生第二段泛化为 `scope_id`,既有行盐逐字节不变(决策 2)。**不分表、不在 `trigger_id` 列做 app_id 双关**(两项替代方案均已评审否决,理由见决策记录)。
2. **Redis 命名空间三级隔离**:web 用户态 / 触发器态(`trigger:{trigger_id}`)/ Service API 态(`service_api:{app_id}:{session_id}`)运行时互不互踢;**命名空间跟随运行入口,不跟随 binding scope**(决策 5)。
3. **不破坏现有回放链路**:加密材料、Redis 键模型、回放主链路核心不动;`http_surface` 只加一个 `source` 分支的最小加法(决策 4,同 trigger 决策 7 的口径)。
4. **敏感边界不变**:PG `wrapped_capture` 与 Redis `login_state` 全加密;`run_binding` 不加密但 TTL ≤ 15min + `run_user_token` 一次性;明文只在创建/重捕获/prepare 三个环节的 API worker 内存存活,不落日志、不进 Celery payload、不经 API 返回(决策 3)。

## 2. 目标

1. **Service API 获得与 trigger 平行、独立的登录态管理**:配置者在 Agent 详情 access 页对声明了 `x-login-*` 的 (工具, 域) 授权捕获,scope=`service_api`;独立台账、独立过期策略、独立撤销、独立 badge,与 schedule/webhook/plugin 各自的 trigger 绑定互不影响。
2. **Service API run 自动取用**:streaming 与 blocking 执行前由服务层 prepare 完成(查表 → 判活 → 行锁 → 解 KEK → 幂等检查 → 写 run-scoped 键),回放链路零修改携带登录态。
3. **全机制平移,零第二套实现**:forward/exchange 双轨捕获、AES-GCM/KEK、状态机、三层 min 过期、登出级联、badge、TTL_CAP 单 env。
4. **存量 trigger 零行为变更**:迁移零重加密、查询谓词等值改写;本期无 union、无跨入口共享注入。
5. **键生命周期 TTL-only + 工具回调同步续期 login_state**——顺带修复 trigger 遗留的"login_state 只写不续"结构缺陷(blocking 默认 1200s > 键 TTL 15min,不修则必发作)。
6. **并发安全**:同 session 并发请求的 prepare 幂等(键新鲜则复用 `run_user_token` 仅续 TTL),收敛"先写 login_state 后写 run_binding"的交换复写窗口(token_mismatch)。

**非目标**见 §8(与 ADR 决策 9 一一对应)。

## 3. 用户故事

**US-1 配置者首次绑定(forward 类型)**

作为 App 持有者,我在 Agent 详情 → access → API 卡片点「登录态管理」,看到按 **published 配置**枚举的、声明了 `x-login-*` 的 (工具, 注册域) 清单。我对其中一行(forward 类)点「授权」:后端从当前 console 请求头取出声明的 cookie、解析自然寿命 → KEK 加密 → 落 `offline_login_bindings`(`scope_type='service_api'`、`scope_id=app_id`、`account_id=我`、`status=active`)。

**验收**:入库字段断言含 `scope_type='service_api'` 且 `app_id == scope_id`;`effective_expires_at` = 三层 min;cookie 明文不落 log/DB 之外;同 (app, 域) 重复授权按唯一冲突拒单或先撤后建(与 trigger 同规则)。

**US-2 配置者首次绑定(exchange 类型)**

点 exchange 类行的「授权」:复用既有 `perform_login_exchange`(无额外输入,loading 提示),捕获集经统一 sink 落本 scope。**验收**同 trigger US-2;失败时按既有 "401 / 4xx / 网络失败" 分类文案。

**US-3 调整过期时间**

在面板对本 scope 的行改过期策略(`follow_cookie` / `custom_days`),`custom_days` 外策略列必须为 NULL;调到 ≤ now 立即置 expired,调大仍 active。**验收**同 trigger US-3。

**US-4 查看绑定状态与剩余时间**

面板行 = 工具名 + 注册域 + credential_hint + 剩余时间四色 badge(≤24h / ≤3h / 已过期 / 已撤销)+ 操作(重新授权/调整过期/撤销),前端倒数无需刷新。**验收**:列表只含 `scope='service_api'` 行;badge 阈值与 trigger 同款。

**US-5 Service API 后台运行取登录态运行(streaming/blocking 同一路径)**

外部系统持 API Key `POST /v1/chat-messages`:服务层在 run 前 prepare(查 `scope='service_api' AND scope_id=app_id` → status/effective/account 三判活 → PG 行锁 → 解 KEK → 写 `run_binding:{tenant}:{session}` 与 `login_state:{tenant}:service_api:{app}:{session}:{domain}`,TTL = min(15min, binding 剩余寿命))→ run 中 Agent 调声明 `x-login-*` 的工具 → 回放携带 capture 调通目标站 → SSE/JSON 正常返回。

**验收**:
- 明文只在 API worker 内存:不落任何日志(含 exception)、不进 Celery payload、不进 RuntimePrincipal、不经响应返回;
- 同 (app, 域) 同一时刻至多一个 worker 在解密写键(PG `SELECT … FOR UPDATE`);
- prepare 失败(全部 binding 不可用)只记日志、run 照常执行(目标站自行 401,平台不吞错不兜底);
- 凭证只流向捕获时声明的域(allowlist + SSRF 防护不变)。

**US-6 撤销、登出与账号停用**

场景 A:面板点「撤销」→ 行置 `revoked`,下一个 run 的 prepare 判活拒绝;
场景 B:console 退出登录 → 级联将名下**全部 scope** 的 binding 置 revoked;
场景 C:账号被停用 → prepare/account 校验兜住。
**验收**:三种场景下正在跑的 run 无感知(键靠 ≤15min TTL 自然消亡,**不允许任何路径主动删键**);错误对用户表现为 console 文案「登录态已过期或已撤销,请重新授权」。

**US-7 存量 trigger 用户升级无感(迁移验收)**

已配过 trigger 登录态的 app 升级到本期版本:无感、无需任何操作。**验收**:
- 迁移后抽样既有行 `derive_kek + open_capture` 与迁移前逐字节一致(迁移正确性单测,门禁);
- trigger run 的注入行为、注入 namespace、回放结果与迁移前一致;
- trigger 控制台列表/捕获/撤销/badge 全量回归通过且**不可见 app 级/其他 scope 的行**(谓词护栏)。

**US-8 同 session 并发调用(prepare 幂等)**

同 session 两个并发请求:run 体经 actor gate 串行;第二个请求的 prepare 发现键新鲜(`run_binding` 未过期且域集合与当前判活通过集合一致)则**复用 `run_user_token`、仅续两类键 TTL、不重写**。

**验收**:并发压测脚本(同 session ≥2 并发 × N 轮)下无 token_mismatch 注入失败;日志可见幂等命中(`prepare idempotent …`)与重建(`prepare rebuild …`)两类路径。

## 4. 功能需求(Function Requirements)

### FR-1 存储统一与迁移(决策 2)

`trigger_login_bindings` → `offline_login_bindings`:

| 变更 | 内容 |
|---|---|
| 表/模型改名 | `TriggerLoginBinding` → `OfflineLoginBinding`;`__tablename__ = "offline_login_bindings"` |
| 加列 | `scope_type` String(16) NOT NULL(`'trigger' | 'service_api'`)、`scope_id` StringUUID NOT NULL;backfill:既有行 `scope_type='trigger'`,`scope_id = trigger_id` |
| 唯一约束 | 重建为 `(tenant_id, scope_type, scope_id, registered_domain)`(`unique_trigger_login_binding` 退役) |
| 列退役 | `trigger_id` 在双读窗口结束后删除;`app_id` 保留(冗余 JOIN;service_api 行不变式 `app_id == scope_id`) |
| 索引 | 先 DROP `idx_trigger_login_binding_tenant_trigger` 再删列;新建 `(tenant_id, scope_type, scope_id)` 复合索引;`account_id` / `(status, effective_expires_at)` / `registered_domain` 三个索引原样保留 |
| 其余 schema | 状态机/过期三要素(TTL 三列 + 策略)/审计列/`tenant_capture_version` 语义全部不动 |

**迁移约束(TRD 逐项落实,均为门禁)**:
1. 迁移正确性单测:抽样既有行,迁移后 `derive_kek` + `open_capture` 与迁移前逐字节一致;
2. 部署顺序:先上双读/双写兼容代码再跑 migration,或停机窗口原子切换(发布文档拍板);
3. KEK `info` 前缀与 `TRIGGER_LOGIN_KEK_INFO_PREFIX` env 视为冻结契约,迁移不得触碰;
4. 运行时 KEK/AAD 推导一律读**行内** `scope_id`,禁止用调用方入参。

### FR-2 KEK/AAD 泛化(决策 2)

- `derive_kek(tenant_id, scope_id, domain, *, version)`、`build_aad(...)` 第二段由 trigger_id 泛化为 `scope_id`;既有行 `scope_id == 原 trigger_id`(UUID 字符串),盐/AAD 逐字节不变,`wrapped_capture` 零重加密。
- `trigger_login_crypto.py` → `offline_login_crypto.py`;占比很小的调用方 import 一并改名(模型/crypto service/console controller)。
- 顺手修正该文件 docstring 的 AAD 描述失真(ADR 附注小债务)。

### FR-3 Console 管理面(决策 3/7/8)

- **入口**:Agent 详情 → access → `ServiceApiAccessCard` 新增「登录态管理」按钮 + Modal(交互范式平移 `AgentApiKeyModal`),管理 `scope='service_api'` 的行。
- **资格清单(eligibility)**:枚举按 agent **published 配置**关联工具集中声明 `x-login-*` 的 (工具, 注册域);复用 `_list_provider_declarations` 并按 scope/role 参数化(draft/published 参数签名由 TRD 定);trigger 侧视图维持既有 PREVIEW 语义不动。
- **授权**:forward / exchange 双轨,完全复用 trigger 侧捕获与统一 sink;捕获归属 `account_id` = 当前操作者。
- **列表 / 调整过期 / 撤销 / 重新授权 / badge**:平移 trigger 四色 badge 与状态机操作时限。
- **新 console API surface**:`/console/api/apps/<app_id>/offline-login-bindings[/*]` 族,鉴权归 App 管理权限;**不经 Service API 对外暴露任何 binding 字段**。
- **跨边界契约护栏(迁移同期)**:① 既有 trigger binding console 响应的 `trigger_id` 字段保留,对 `scope='trigger'` 行以 `scope_id` 值回填(前端零改动);② trigger 面板两处查询加 `scope_type='trigger'` 谓词(`list_bindings_by_trigger`、`_find_binding_by_domain`)。

### FR-4 Service API 运行时取用(决策 4,本期核心新链路)

`offline_login_binding_crypto_service.prepare_for_run`(由 trigger 版泛化):

- **挂载点**:`AgentServiceApiService.execute()` 之前(session_id 已知),streaming / blocking 共用;**无 cleanup 挂载点**(TTL-only;禁止在 SSE finally/GeneratorExit 路径删键)。
- **查询**:`tenant_id AND scope_type='service_api' AND scope_id=app_id`;三判活(binding active / `effective_expires_at > now` / account active)、行锁、skipped 语义与 `PrepareResult` 全部平移。
- **幂等化(决策 4 新增语义)**:命名空间内 `run_binding` 未过期且其 `items_by_domain` 域集合 = 本次判活通过集合 → 复用 token、仅续两类键 TTL、更新 `last_used_at`、返回 ok;否则重建(新 token + 聚会写键)。
- **写键**:`run_binding` value = `{user_token, cookies:{}, items_by_domain, source:"service_api_login_binding", binding_ids, app_id, session_id}`(跨进程 JSON 契约);`login_state` 按域分写、同 token 加密;TTL = `min(15min, effective_expires_at - now)`。
- **失败兜底**:prepare 任何异常只记结构化日志(无明文),run 照常执行。
- **trigger 侧平移**:prepare 查询谓词等值改写为 `scope_type='trigger' AND scope_id=…`,其余流程不变。

### FR-5 回放面接入(决策 5)

- `http_surface._attach_login_forward_context`:新增 `source == "service_api_login_binding"` 分支,`effective_user_id = f"service_api:{app_id}:{session_id}"`(取自 run_binding value,不重新解析请求);`source == "trigger_login_binding"` 分支逐字不动。
- **login_state 续期(修遗留缺陷)**:续 `run_binding` TTL 的既有路径上,同步对同命名空间全部 `login_state:*` 键 EXPIRE 一次(域清单经 `read_login_state_domains` 枚举);对 web/trigger/Service API 三面同生效、幂等无害。

### FR-6 机制平移与机械改名清单

| 平移(零语义变化) | 机械改名(语义零新逻辑) |
|---|---|
| 状态机 active → revoked/expired、撤销原因枚举 | 模型类 / crypto service / 捕获 sink 的命名 |
| 登出级联(WHERE 只含 account_id + status,天然覆盖全部 scope) | revoke task 文件与函数、celery 注册串;顺手清 L96-101 死代码 |
| 三层 min 过期 + `TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS` 单 env(默认 90d) | `trigger_login_crypto.py` → `offline_login_crypto.py` |
| badge 阈值、`last_used_at` 审计、行锁 | trigger 面板查询谓词(见 FR-3) |
| 撤销不影响在跑 run(≤15min TTL 兜底) | `cleanup_run_scoped_keys` 去留 TRD 拍板(当前无调用方) |

## 5. 端到端时序(高层)

**授权(forward)**:

```
配置者(浏览器,已登录目标域) → Console UI「授权」
  → POST /console/api/apps/<app_id>/offline-login-bindings/authorize(forward)
  → service: 取声明 cookie → 算 item_expires_at → derive_kek(tenant, app_id, domain, v)
  → AES-GCM seal → INSERT offline_login_bindings(scope_type='service_api')
  → 返回 binding_id + 自然到期日(明文 cookie 出内存即弃)
```

**授权(exchange)**:同上,唯捕获环节替换为 `perform_login_exchange` 调目标站 → compute_captures → 统一 sink。

**运行(Service API streaming)**:

```
外部系统 POST /v1/chat-messages (Bearer AppKey, response_mode=streaming, [session_id])
  → validate_app_token → EndUser/RuntimePrincipal(NoCredentials)
  → AgentServiceApiService:
      prepare_for_run(scope=('service_api', app_id), session_id)
        ├─ 幂等命中 → 续 TTL,零重写
        └─ 首次/过期 → 三判活 → 行锁 → open_capture → token → 写 run_binding + login_state
      → execute_run() → agent loop → 工具调声明 x-login-* 的接口
          → _attach_login_forward_context: 读 run_binding → source 分支
          → 解 login_state(service_api: 命名空间)→ 回放 cookies/headers → 目标站 200
          → (同时)续 run_binding + login_state TTL
      → SSE 事件流出;断连/结束 → 不删键,TTL 自然过期(≤15min)
```

**并发同 session**:两个 POST 先后到达 → 两个 prepare 均可能先于 gate 执行;后者幂等命中前者写入(键新鲜)→ token 不变 → A run 的工具回调读到的 token/密文始终同源。

## 6. 非功能需求

- **安全**:明文约束(无日志/无 Celery/无响应返回);登录态只流向声明域(allowlist + SSRF);KEK 由平台 SECRET_KEY 派生(与 trigger 同结论:接受平台守护责任,后续转 `agent-secret-store` key reference);Service API 不经对外 API 暴露 binding 任何字段。
- **性能**:prepare 每 run 至多一次 PG 查询 + N 域 AES-GCM(幂等命中时零解密);工具回调每调用至多 2 次 Redis EXPIRE 批;不引入 per-tool-call PG 访问。
- **可用性**:prepare 失败 run 降级继续;Redis 故障时 run 仍可执行(仅登录态缺失,目标站 401 如实上报)。
- **兼容性**:迁移双读窗口;console 响应契约对 web 前端 zero-change(`trigger_id` 回填);run_binding JSON 新增字段对老 reader 向前兼容。
- **审计**:binding `last_used_at`、prepare 注入/幂等/重建与 skipped 的结构化日志(无明文、无 cookie 关键词)。

## 7. 验收标准

**M 迁移门禁:**
- [ ] 迁移单测:抽样既有行迁移前后 `derive_kek + open_capture` 逐字节一致;唯一约束/索引重建正确;
- [ ] 双读窗口内新旧代码对同一行读写一致。

**A 授权面:**
- [ ] forward/exchange 授权各一条绿路径;域不在声明内拒单;(app, 域) 唯一约束生效;
- [ ] 过期策略三层 min;badge 四色与剩余时间倒数正确;撤销→ 下一次 prepare 判活拒绝。

**R 运行时:**
- [ ] 真实 E2E(本地):对已配登录态的 app `POST /v1/chat-messages`(streaming)发「查询一下 apm 的登录人信息」,工具回放携带登录态返回 200、SSE 正常终结;blocking 同验;
- [ ] 解 KEK 明文不出现在任何日志/异常文本;
- [ ] prepare 幂等:第二轮同 session 请求日志见 `idempotent`,token 复用;
- [ ] 键 TTL-only:日志全程无 DELETE run_binding/login_state 调用;断连 run 后键在 TTL 内仍在、≤15min 后自然消失;
- [ ] login_state 续期:>15min 的长 run(或 ttl 调小模拟)中途工具回调仍解密成功。

**C 级联与并发:**
- [ ] 登出级联覆盖 trigger + service_api 两种行;正在跑的 run 无感知;
- [ ] 同 session 并发压测脚本:0 例 token_mismatch。

**G 回归:**
- [ ] trigger 控制台全量回归(list/capture/revoke/badge);trigger run 注入回归(schedule E3/E4 既有门禁重跑);
- [ ] web 用户态 login-state-forward 链路回归通过不动;
- [ ] 迁移前后跨 scope 可见性断言:trigger 面板不可见 service_api 行,反之亦然。

## 8. 边界(Out of Scope)

与 ADR 决策 9 一一对应:

- **app 共享级绑定**(`scope='app'`)——后备需求,增量路径已写明(同表同列放开枚举 + prepare 并集分支)
- end_user 级绑定/隔离;end_user 自助捕获端点
- 主动到期提醒(邮件/站内/Celery beat)——badge 为唯一感知手段
- Console trigger 面板与新面板 UX 合一
- 重构 `login_forward_store.py` / `login_forward_crypto.py` 用户态路径
- trigger 路径命名空间与 advisory lock 改造
- 配额、billing、跨 App 共享
- Preview 面(用户在场,已由 web login-state-forward 覆盖)

## 9. 依赖与前置

| 依赖项 | 状态 | 说明 |
|---|---|---|
| [trigger-login-binding](./trigger-login-binding.md) 全套机制 | 已完成 | 本需求将其泛化为脱机登录态领域 |
| [login-state-forward](./login-state-forward.md) / exchange 生命周期 | 已完成 | 仅加 source 分支,主链路不动 |
| [agent-service-api](./agent-service-api.md)(chat-messages / session 续聊) | 已完成 | prepare 挂载点 |
| Alembic migration 基础设施 | 已实现 | rename + 加列 + backfill 常规操作 |
| [agent-secret-store](../01-需求池/agent-secret-store.md) | 待做 | KEK 托管的远期迁徙目标,不阻塞本期 |

## 10. 风险

| 风险 | 等级 | 缓解 |
|---|---|---|
| SECRET_KEY 派生 KEK,泄漏则全量 binding 可解 | 高 | 与 trigger 同结论;后续转 `agent-secret-store` key reference |
| 表重命名 + backfill 迁移出错影响存量 trigger 授权 | 中 | 迁移单测锁定逐字节一致;分步 deploy(先兼容代码后迁移) |
| App Key 泄漏 + Service API 登录态的组合暴露 | 中 | App Key 本即完全信任域;allowlist + SSRF 不变;凭证只流向声明域 |
| 同 session 并发 prepare 交换复写窗口 | 中 | prepare 幂等化;并发压测脚本验收 |
| 15min 键 TTL < 长 run 时长,login_state 提前过期 | 中 | 工具回调同步续期两类键(FR-5) |
| 明文经任何跨进程通道传递 | 禁止 | 明文只在 API worker 内存;跨进程只传 run_user_token |
| 配置者离职/INACTIVE 后 binding 残留 | 中 | 登出级联 revoke + prepare 双保险判活 |

## 11. 里程碑

| 里程碑 | 内容 | 验收口 |
|---|---|---|
| M1 存储与泛化 | 表 rename/migration/模型改名/KEK·AAD 泛化/机械改名清单 | 迁移单测 + trigger 回归绿 |
| M2 Console 管理面 | eligibility + 授权/列表/撤销/badge + 面板 UI + trigger 谓词护栏 | 授权面 AC 全绿 |
| M3 运行时链路 | prepare(幂等)+ http_surface 分支 + login_state 续期 + TTL-only | 运行时/并发 AC 全绿 |
| M4 验收与回归 | 全部 AC + trigger/web 回归 + 真实 E2E(apm 类工具) | 按 §7 逐项勾选 |

里程碑间为依赖链(M1 → M2/M3 可并行 → M4),不给绝对日期。

## 相关决策

- [ADR: Service API 登录态绑定(本需求 9 项决策)](../10-决策记录/service-api-login-binding-decisions.md)
- [ADR: trigger-login-binding 决策 2/3/4/5/5.5/6/7(机制平移基准)](../10-决策记录/trigger-login-binding-decisions.md)
- [ADR: agent-service-api 决策 2(API Key 信任边界)/决策 9(接口形态)](../10-决策记录/agent-service-api-decisions.md)
