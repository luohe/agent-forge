# Console 京东 SSO 登录决策记录

> 状态: 草稿 | 日期: 2026-10-31

## 关联文档

- 需求来源: [console-jd-sso-login](../01-需求池/console-jd-sso-login.md)
- PRD: [console-jd-sso-login](../02-PRD/console-jd-sso-login.md)
- TRD: [console-jd-sso-login-backend](../03-TRD/console-jd-sso-login-backend.md) / [console-jd-sso-login-frontend](../03-TRD/console-jd-sso-login-frontend.md)

---

## 决策 1: ssa 验票频率 — callback 一次 + refresh 续期第二次,不做每请求验票

### 背景与候选方案

sso 接入的验票时机有三个可选位置,对应三类失效窗口:

| 候选 | 做法 | ssa 调用成本 | 下线延迟(用户在 ssa 侧被停用 ERP 后多久失效) |
|---|---|---|---|
| A. 仅 callback 验一次 | callback 验票 → 签本地 access(60min)+ refresh(30d),refresh 不验 | 仅登录一次 | 在 refresh 有效内**最长 30 天** |
| B. 每请求验票(configcenter 实现) | 全局 Guard 每请求 `verifyTicket` | 每 console API 一次调用,高频繁打 ssa | T+0 实时 |
| C. callback 验一次 + refresh 续期点验第二次(选定) | 策略 A 基础上,`POST /console/api/refresh-token` 对 `provider="jd_sso"` 绑定的账号再验一次 | 每 60min 一次/人(access_token TTL) | **≈ access_token TTL = 60min** |

### 官方 SSO SDK 3.0 的语义(决策的核心依据)

官方 SDK 接入文档(`sso.properties` 配置项,见 PRD §1 背景)明示了官方并非"每请求真打 ssa":

| 配置 | 默认 | 含义 |
|---|---|---|
| `sso.enableLocalCache` | true | ticket→用户信息本地缓存(官方不建议改) |
| `sso.cacheTime` | **1800 秒(30 分钟)** | 本地缓存窗口 |
| `sso.cacheSize` | 50000 | 缓存条数 |
| `sso.enableDegrade` | true | ssa 故障时按缓存维持,不拒绝服务 |

即官方选择本身就是"拦截器查缓存 + 30min 缓存 + 故障降级"——官方下线延迟承诺就是**缓存时长量级**而非 T+0;官方也接受 ssa 不可用时按缓存维持服务(fail-open),而非全线踢出用户。

configcenter(我们唯一 o2o 参考实现)之所以真正做到"每请求真打 ssa",是因为它**没有本地 token 体系**,不具有代表性。它所在团队是内部小流量工具用户基数低(~几十人),勉强吃上高频繁调用;AgentForge 预期用户量级是它的 10 倍以上。

### 选择:C 档(callback + refresh 续期点),选取理由

1. **与官方语义等价**:用户下线延迟 = access_token TTL(60min) 在官方 cacheTime(30min) 同一个"分钟级"量级,对外行为差异不可感知。
2. **做出 T+0 外部承诺的收益不足以让出成本**:多租户场景里"前员工还能用 60min "不是高风险前员工所在 tenant 内一定有租户管理员(w/TenantService)可以快速踢人;技术不应该承担组织管理职能。
3. **热路径零额外调用**:只在低频续期点验,平均 p ≈ 每用户每小时 1 次,全体折算后对 ssa 服务的压力可以忽略;也不含 ssa 抖动 → 全站挂的强耦合。
4. **架构后续好演进**:验证层是 `libs/jd_sso.py` 独立 Gateway,将来若安全审计明确要求 T+0 下线,同一 Gateway 可以被注入到 refresh-token 之外的另一个钩子点,不需要重构。

### 具体行为(与 PRD FR-9/US-7 对应)

- **触发**: `JD_SSO_ENABLED=true` AND 请求 account 存在 `provider="jd_sso"` 绑定
- **ticket 存在且验票成功** → 照常签发新 access_token
- **无 cookie 或 verify_ticket 返回 REQ_FLAG=false** → 401 + message `SSO 登录已过期,请重新登录`
- **ssa 网络故障/超时** → **降级放行 + 告警**(fail-open,对齐官方 enableDegrade 语义);ssa 大面积故障期间用户仍可按 access_token TTL 60min 的粒度持续续期,不会被全站踢出

### 非选择(B 档)为什么没选

- 成本: console 前端一次页面加载并发 5+ API 请求,生产每用户每天 500+ 验票调用,用户基数翻倍后 ssa 侧可能触发频控或被官方团队约谈
- 可用性: ssa 抖动 = dify 全站用户 API 请求全部失败,即使本地 token 依然有效;这与官方"enableDegrade 防抖动"意图背道而驰
- 工程性: dify 已有 token/OAuth 体系,本 PRD 的一个核心设计约束就是"**零侵入 oauth.py/login.py 主链路**";B 档必须动主链路

### 与触发器/Service API 登录态绑定的边界

本决策解决的是**控制台用户在场登录**(agent 无关);Agent 运行时调第三方工具的登录态是另一条链路,见 [trigger-login-binding-decisions](./trigger-login-binding-decisions.md) 与需求池条目 [service-api-login-binding](../01-需求池/service-api-login-binding.md)。两套机制**弦绑一言不发**——sso 登录的用户 token 从不被 agent 复用。

---

## 遗留决策点(TRD 阶段产出)

**状态汇总**:D-2/D-3/D-5/D-6 已收敛进 [backend TRD §3.9](../03-TRD/console-jd-sso-login-backend.md);D-4 已选方案(ReturnUrl query 透传)但**实现 PR 之前必须实测**(backend TRD §5 实测清单),失败则走 TRD 中登记的 cookie 降级路径,不另开新决策。

| # | 决策题 | 结论 | 状态 |
|---|---|---|---|
| D-2 | `RefreshTokenApi` 加 sso 分支时的异常表述形式,如何与水既有 `Unauthorized/AccountNotFoundError` 错误体系对齐 | 沿用 `SimpleResultMessageResponse(result="fail", message=...)+ 401`,controller 边界转 message,不引入包裹异常到 HTTP 面 | **已收敛** → backend TRD §3.9 |
| D-3 | cookie 拒绝时 message 文案 | 续期 `SSO 登录已过期,请重新登录`;callback `SSO 登录失败,请重试` / `SSO 登录服务暂不可用,请稍后重试`,复用既有 `/signin?message=...` banner 机制(SSO 为缩写全文统一大写) | **已收敛** → backend TRD §3.9 |
| D-4 | callback 里 state(invite_token)透传方式:ssa ReturnUrl 本身带 query 是否会被无剥 query 转发 | **选 ReturnUrl query 透传,实证通过**:2026-11-03 第 3 问(verifyTicket 协议)+ 2026-11-04 第 1 问(ReturnUrl query 保留,agent-forge.jdtest.net hosts 回环实测 `?state=ABC123` 零截损);TRD §3.9 降级 cookie `jd_sso_state` 方案作为未启用备份保留 | **已收敛(2026-11-04)** |
| D-5 | 生产域名选定;第一期只上独立域,后续是否合并 h2o.jd.com 子路径 | 本期仅 `agent-forge.jd.com`(生产)+ `agent-forge.jdtest.net`(测试/联调);原拟 `dify.jd.com` / `dify.jdtest.net` 双域名经 DNS 实证均已被他团队真实占用(2026-11-03 dig + HTTP fingerprint 确认),故改用 agent-forge——品牌与 AgentForge 目标形态完全一致;当前 GSLB 挂名无后端可挑战,jdtest 侧完全空——两者均不阻塞;合并 h2o 属部署层独立需求,本期不做 | **已收敛** → PRD §2/§9 + backend TRD §3.9 |
| D-6 | SystemFeature JSON 中除了 `enable_jd_sso_login` 是否还需要额外字段(如 `sso_login_button_label`)| 本期不加,i18n 固定文案,避免配置冗余;将来多部署形态多文案时再扩展 | **已收敛** → backend TRD §3.9 / frontend TRD §3.4 |
| D-7 | `JD_SSO_ENABLED=true` 但 `KEY/TOKEN/APP_URL` 任一缺配时的运行行为 | **优雅降级**(2026-11-03 从"启动 raise 校验"反转):服务正常启动;`SystemFeature.enable_jd_sso_login` 四元组判定返 `false`;sso.py 端点统一 400 `{"error":"SSO login is not configured"}`;启动打一条 `WARNING`(不带明文凭证);**不** raise 避免把可选登录方式变成部署错误瘫痪面 | **已收敛** → PRD FR-1 / backend TRD §3.1 / 拆解 B1.2/B1.5 / AC-4 |
| D-8 | 跨域路径的完整票证链:`sso_service_ticket` 能否直接喂 verifyTicket | **不能——必须先 getTicket 换票**(2026-11-04 E2E 实证修正):`BJ.xxx` 是 ssa §5.3 的一次性 service ticket(30s TTL),verifyTicket 只接受 `sso.jd.com` cookie 形态的正式票,直接验 ST 一律 `REQ_CODE=3`(ssa 官方码表:TICKET_ERROR=无效 ticket,与 URL/签名无关——此前"ReturnUrl 严格匹配"假说证伪);正确链路 = callback 收到 ST → `GET /api/getTicket` 换正式票 → `verifyTicket` → **自写 host-only cookie `jd_sso_exchanged_ticket`** 供决策-1 guard 续期复用。cookie 名必须与官方 `sso.jd.com` 区分:跨域浏览器可能同时持有其它域级同名遗留票(如生产 .jd.com 票在 ssa.jdtest.net 测试时),重名 cookie 服务端取值不确定,实测 guard 误取生产票导致 401 | **已收敛(2026-11-04 E2E)** → backend TRD §3.3 |
| D-9 | 自有登录(邮箱密码/验证码)与京东 SSO 并存时,登录页展示哪些入口 | **SSO 唯一入口**:`SystemFeature.enable_jd_sso_login` 为真时,登录页只保留京东 SSO 按钮;邮箱密码/验证码表单、"或"分隔线、注册链接、初始化管理员链接、社交登录与企业 SSO 一并隐藏。只收敛**入口可见性**,后端 `/login`、`/signup`、OAuth 端点行为不变(直连 URL 仍可达),因此 SSO 配错时仍可由运维走初始化/邮箱链路恢复。`enable_jd_sso_login` 为假时完全回退系统特性原逻辑,不影响其它部署形态。后续若要"SSO 可用但保留邮箱备用",应新增显式配置开关而非改回隐式并存 | **已收敛(2026-11-04)** → `web/app/signin/normal-form.tsx`(`isJdSsoOnly`) |
| D-10 | 未注册的京东账号首次 SSO 登录,是否自动开通账号与工作区 | **自动开通**:SSO 回调复用 `_generate_account`,按 `provider=jd_sso` open_id → email 顺序匹配,均未命中且 `is_allow_register` 为真时调 `RegisterService.register` 建号并绑定,`oauth_new_user=true` 返回前端;随后 `create_owner_tenant_if_not_exist` 建个人工作区,受 `ALLOW_CREATE_WORKSPACE` 与 license workspace 配额约束。两个开关默认 `false`(仓库模板原值),SSO-only 部署下必须显式置 `true`,否则表现为 `Invalid email or password` / `Workspace not found`;已存在的邮箱账号会被邮箱匹配后自动绑定 `jd_sso`,不重复建号。开关只放行"通过 ssa 验票的 JD 员工",不放行匿名注册 | **已收敛(2026-11-04)** → `docker/envs/core-services/shared.env.example` |
