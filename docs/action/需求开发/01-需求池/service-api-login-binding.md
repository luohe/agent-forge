# Service API 登录态绑定(Service API 纳入统一的脱机登录态绑定)

> 状态: 已确认 | 日期: 2026-10-31

## 关联文档

- 前置(同源领域): [trigger-login-binding](./trigger-login-binding.md)
- 前置(信任边界): [agent-service-api](./agent-service-api.md)
- 前置(加密与回放机制参照): [login-state-forward](./login-state-forward.md)、[login-state-exchange-lifecycle](./login-state-exchange-lifecycle.md)
- 决策记录: [service-api-login-binding-decisions](../10-决策记录/service-api-login-binding-decisions.md)(本需求的议题收敛处)
- PRD: [service-api-login-binding](../02-PRD/service-api-login-binding.md)
- TRD: 未建(待 PRD 确认后补)

---

## 一句话

把 [trigger-login-binding](./trigger-login-binding.md) 确立的「**脱机登录态绑定**」领域收敛为**单一统一表**:绑定归属 App(或 App 下的具体 trigger),KEK/捕获/状态机/过期/撤销机制共享;Service API 作为第二条脱机调用面纳入该机制——绑定仅设**入口专属级**(各 trigger、Service API,独立捕获/撤销/TTL,互不影响);app 共享级(一次授权全部脱机入口)不进入本期,列为后备需求(TRD 拍板修订,2026-10-31)。

## 优先级

**P2(能力分区扩展)**——trigger-login-binding 已把"用户不在场"的登录态问题在触发器路径闭环;Service API 是第二条"用户不在场"路径(API 调用方只持 API Key + user 字符串,不可能提供登录态)。当前 Service API 调声明了 `x-login-*` 的工具时必然失败(无任何登录态来源)。

## 背景(实证)

### 现状:Service API 链路完全没有登录态注入点

- 入口 `POST /v1/chat-messages`(agent 分支):[completion.py:417-523](../../../api/controllers/service_api/app/completion.py),鉴权链是 `validate_app_token`([wraps.py:105-147](../../../api/controllers/service_api/wraps.py)) → App Key + body `user` 字符串 → `EndUser`,**请求里没有任何凭证字段**。
- `RuntimePrincipal` 组装:[completion.py:99-110](../../../api/controllers/service_api/app/completion.py),`actor_type="service_end_user"`,无凭证。
- 登录态回放的唯一数据源是 Redis `run_binding:{tenant}:{session}`([login_forward_store.py:47](../../../api/core/tools/utils/login_forward_store.py)),只有三类触发器 task(`webhook_tasks` / `workflow_schedule_tasks` / `trigger_processing_tasks`)和 web 用户态入口会写;**Service API 路径从不写,`_attach_login_forward_context` 必然拿不到 binding**。
- 回放分支:`http_surface.py` `_attach_login_forward_context` 目前只识别 `source == "trigger_login_binding"`([http_surface.py:846-855](../../../api/core/agent_sdk/node/http_surface.py)),其余 source 无对应命名空间。

### 领域判断:这是一个领域,不是两个需求

`trigger_login_bindings` 回答的问题本质是"**这个 App 脱机运行时,能不能持有并使用对某域的登录态**"。schedule / webhook / plugin / Service API 全是"用户不在场"的脱机调用面;绑定按 trigger 划分是第一消费者的实现巧合(eligibility 恰好按 trigger 列工具),不是领域本质。因此本需求:

- **不新建第二套存储/加密/捕获/撤销机制**;`trigger_login_bindings` 重命名为 `offline_login_bindings`,加 `scope_type + scope_id` 判别(`'trigger' | 'service_api'`),既有 trigger 行 backfill 语义不变
- **每个入口只有自己的 scope**:trigger 级绑定仅服务本 trigger;service_api 级绑定仅服务 Service API 入口;**无跨入口共享层**(app 级本期不做)

## 范围

**在范围内:**

- 存储统一:`trigger_login_bindings` → `offline_login_bindings` 重命名 + `scope_type`/`scope_id` 加列 + 唯一约束重建 `(tenant_id, scope_type, scope_id, registered_domain)`;既有 trigger 行 backfill,KEK 盐不变**零重加密**
- KEK 派生泛化:`derive_kek(tenant, scope_id, domain, version)`,不产生第二套 crypto 模块
- Console 管理面:Agent 详情 access 页 `ServiceApiAccessCard` 增加"登录态管理"入口(管理 `scope='service_api'` 的行);trigger 面板交互不变(查询谓词加 scope)
- 捕获沿用 forward / exchange 双轨 + 既有 sink 解耦
- Service API 运行时取用:prepare(查表→判活→行锁→解 KEK→写 run-scoped Redis)→ 既有回放链路;**键生命周期 TTL-only,无主动 cleanup**(同名 session 键新鲜时 prepare 幂等复用 token);挂在 `AgentServiceApiService` 执行路径,streaming / blocking 共用
- 运行时查询 union:trigger run = `{scope=trigger, 本 trigger}` ∪ `{scope=app, 本 app}`,同域冲突 trigger 级优先;schedule/webhook/plugin 自动获得 app-scope 覆盖
- run-scoped 命名空间:`login_state:{tenant}:service_api:{app_id}:{session_id}:{domain}`(session 级隔离;trigger 路径命名空间不变)
- 过期三层 min + TTL_CAP 90d + console badge 过期感知;第一期无主动通知

**不在范围内:**

- **end_user 级绑定/隔离**——[agent-service-api 决策 2](../10-决策记录/agent-service-api-decisions.md) 已定 API Key 是 App 级完全信任边界,end_user 仅作标识;本需求在该边界内工作,不虚构 end_user 安全边界
- end_user 自助捕获(客户端经 API 上传 cookie)——后续需求
- 主动到期提醒(邮件/站内消息/Celery beat)
- Console trigger 面板交互改造(仅内部查询谓词加 scope;统一面板属后续 UX 优化)
- 重构 `login_forward_store.py` 回放链路 / 改 `login_forward_crypto.py` 用户态密钥路径(仅复用)
- 配额、billing 挂钩

## 动机与边界

**动机**:AgentForge 的 Service API 是对外主调用面;外部系统调 agent 完成需要登录态的任务(查 APM、发京 ME 等)时,调用方是机器、没有浏览器登录态可转发,必须由 App 持有者预授权持久 capture 供运行时取用。该诉求与触发器同源,共享存储与机制是领域应然。

**边界:**

1. TTL 硬上限默认 90 天;capture 自然寿命到期后目标站自行 401,不兜底不吞错。
2. 配置的 console 操作者(`account_id`)登出/INACTIVE 时,名下 binding 级联不可用(沿用 trigger 决策 6 路径;统一表后级联天然覆盖全部 scope)。
3. 明文只在"创建 / 重捕获 / 运行时 prepare"三个环节内存存活,不落日志、不进 Celery payload、不经 API 返回。
4. App 级绑定生效后,该 app 任何脱机入口的运行都能使用——这是"app 归属"的如实表达;操作者要按域最小化授权。
5. 既有 trigger 级绑定语义**不被本需求改变**:它仍只服务自己的 trigger;union 查找中同域时 trigger 级优先。

## 关键设计点(决策详情见 ADR)

| 议题 | 选择 | 理由 |
|---|---|---|
| 存储 | **统一表** `offline_login_bindings` + `scope_type/scope_id` 判别;trigger 表重命名迁移 | 同一领域;双表=全部机制双份维护 |
| 绑定粒度 | scope 两级:**trigger 级(既有)+ service_api 级(新增,Service API 入口专属)**;无 app 共享级(后备需求)、**无 end_user 维度** | 每个入口独立管理各自绑定;end_user 不是安全边界(agent-service-api 决策 2) |
| 加密 | KEK 派生第二段泛化为 `scope_id`;既有行零重加密 | salt 本就含对象 id,泛化即兼容 |
| 明文进入 binding | forward / exchange 双轨,复用 trigger 已做好的 sink 解耦 | 零新 SSRF 面 |
| 运行时取用 | 服务层 prepare(TTL-only 键生命周期,键新鲜时幂等复用 token),不改回放主流程 | 回放链路只认 Redis 键存在;主动删键会抽走在跑 run 的注入(trigger 已否决同方案) |
| 运行时查找 | **无 union**:每个 run 只查自己入口 scope(trigger run 查本 trigger;Service API run 查本 app 的 service_api) | 存量 trigger 查询语义零变化;Service API 查询与既有形态同构 |
| 命名空间 | Service API:session 级 `service_api:{app}:{session}`;trigger 路径不变 | 同 app 并发 run 是常态;trigger 的 advisory lock 不可用;session 级隔离异 session 互踩,同 session 并发竞态由 prepare 幂等收敛 |
| 撤销/过期/感知 | 全部沿用 trigger 决策 4/5/6;统一表后级联与 badge 天然覆盖 | 语义同构,无新决策成本 |

## 依赖

| 依赖项 | 状态 | 说明 |
|---|---|---|
| `trigger-login-binding` 全套机制(KEK/sink/prepare/cleanup/badge) | 已完成 | 本需求将其泛化为脱机登录态领域 |
| `login-state-forward`/`login-state-exchange-lifecycle` 回放链路 | 已完成 | 仅加 source 分支,不改主流程 |
| `agent-service-api`(chat-messages / session_id 续聊) | 已完成 | 接入点 |
| Alembic migration 基础设施 | 已实现 | rename + 加列 + backfill 常规操作 |

## 风险(TRD 阶段逐项回表)

| 风险 | 等级 | 缓解 |
|---|---|---|
| SECRET_KEY 派生 KEK,泄漏则全量 binding 可解 | 高 | 与 trigger 同结论:接受平台层面守护责任,后续转 `agent-secret-store` key reference |
| App Key 泄漏 + app-scope 绑定登录态的组合暴露 | 中 | App Key 本即完全信任域;工具声明域 allowlist + SSRF 防护不变;登录态只流向声明域 |
| 表重命名 + backfill 迁移出错影响既有 trigger 授权 | 中 | 迁移单测锁定:既有行 (scope_type='trigger', scope_id=原 trigger_id) 查询/解密结果与迁移前逐字节一致;分步 deploy(先兼容代码后迁移) |
| Service API scope 谓词写错,错读他 app 绑定 | 低 | 查询强制 `scope_id=app_id` + 租户链过滤;单测锁跨 app/跨 scope 不可见 |
| 配置者离职/INACTIVE 后 binding 残留 | 中 | 登出级联 revoke + prepare 双保险判活(沿用 trigger;统一表天然覆盖) |
| 同 session 并发请求 prepare 交换复写窗口 → token_mismatch | 中 | prepare 幂等化:同名 session 键新鲜则复用 token 仅续 TTL;残余过期重建窗口与 trigger 现网同语义 |
| 15min 键 TTL < blocking 默认 1200s,login_state 先于 run 结束过期 | 中 | 工具回调续 run_binding 时同步续同命名空间 login_state(trigger 遗留结构缺陷,本需求顺带修复) |
| 明文经任何跨进程通道传递 | 禁止 | 明文只在 API worker 内存;跨进程只传 run_user_token |
