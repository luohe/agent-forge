# Console 京东 SSO 登录(console 接入 ssa.jd.com 统一认证)

> 状态: 草稿 | 日期: 2026-10-31

## 关联文档

- 前置(登录链路): [agent-service-api](./agent-service-api.md)、[service-api-login-binding](./service-api-login-binding.md)(脱机登录态,与本需求用户态登录正交)
- 决策记录: [console-jd-sso-login-decisions](../10-决策记录/console-jd-sso-login-decisions.md)(决策 1: 验票频率;其余 TRD 阶段产出)
- PRD: [console-jd-sso-login](../02-PRD/console-jd-sso-login.md)
- TRD: [console-jd-sso-login-backend](../03-TRD/console-jd-sso-login-backend.md) / [console-jd-sso-login-frontend](../03-TRD/console-jd-sso-login-frontend.md)
- 任务拆解: [console-jd-sso-login](../07-任务拆解与排期/console-jd-sso-login.md)
- 外部参照: o2o/configcenter(NestJS) SSO 接入实现([auth.service.ts](../../../../o2o/configcenter/src/modules/auth/auth.service.ts) 同款协议)
- 官方协议文档: [SSO SDK 3.0版接入文档](https://joyspace.jd.com/pages/zSovxYW4CUVXpZh3q8dE)、[经典版接入文档](https://joyspace.jd.com/pages/K1kzMQvXhTVM0PSqoRrI)、[JoyID 开放平台接入指南](https://joyspace.jd.com/pages/mg3qbq38BnNkKgPgPxtX)

---

## 一句话

让 agent-forge.jd.com 的 console 登录接京东内网统一认证 `ssa.jd.com`:用户不再维护 dify 独立账号密码,登录页跳 ssa → ssa 登录后回跳 dify → dify 验证 `sso.jd.com` cookie → 自动建/绑账号并签 dify 本地 token,与 GitHub/Google OAuth 走同一套账号生命周期。

## 优先级

**P1**——京东内网部署的前置功能;没有它所有内部用户都要单独注册 dify 账号,AgentForge 的用户增长/tenant 绑定完全无法落地。

## 背景(实证)

### ssa 协议与平台现实

- **ssa 不支持标准 OIDC/OAuth2**(三端点 authorize/token/userinfo);探测 `/.well-known/openid-configuration` 302 回登录页、`/oauth2/authorize` 等全 404。是唯一权威结论的实证基础,放在 [ssa-login-protocols] memory 里。
- **jd.com 域应用可用"方案一"**:sso 登录页 `https://ssa.jd.com/sso/login?ReturnUrl=X` 登录完成后向 `.jd.com` 域写 cookie `sso.jd.com`(ticket)、并 302 回 X,**回跳 URL 不带 code**。后端每次请求读 cookie 调 `GET {ssoAppUrl}/api/verifyTicket?ticket=&url=&ip=&app=&time=&sign` 验票拿用户,`sign = md5(appToken + time + ticket)` 小写 hex。`ssoAppUrl` 生产为 `http://ssa.jd.local`,预发 `https://beta-ssa.jd.com/`,测试 `https://ssa.jdtest.net/`。
- **凭证发放**:JoyID 开放平台 `https://am.jd.com/page/access/staff/sso` →「能力接入-员工账号 SSO」→「新增 SSO 接入」(能力类型"ssa 内网统一登录页")→ 域名 agent-forge.jd.com 审批 → 发放 AppKey + AppToken。测试环境公用凭据 `appKey=test3 / appToken=347c6161e79f4b6a8873202dd5fe7e8f`,开发期零申请可跑通。
- **方案二(非 jd.com 域)存在但本需求不用**:非 jd.com 域应用回跳时 query 拼一次性票据 `sso_service_ticket=BJ.xxx`,形态类似 OAuth code——保留将来「合并到 h2o 子路径外的其他部署形态」的扩展口。

### 同源实现参照(o2o/configcenter)

- 前端 `configcenter-front/src/utils/login.tsx` 按 env 分流 sso 登录地址;`axios.ts` 响应拦截 401 弹 Modal → 整页 `window.location.href = sso/login?ReturnUrl=...`;local 环境回跳 jdtest 后手工种 cookie 到 localhost。
- 后端 `configcenter/src/modules/auth/{auth.guard,auth.service}.ts`:全局 `APP_GUARD`,每个请求从 cookie 读 `sso.jd.com` 验票;凭证 `sso.key/sso.token` 从 DUCC 下发(不进代码库)。
- **dify 的对应改造要少于 configcenter**:dify 已有完整的本地账号/token 生命周期(RegisterService/AccountService/login/passport.py),只需把"验票拿用户"接进现有 `_generate_account`/`_redirect_with_console_session` 即可,不做每次请求在线验票。

### dify 现状要改的面(代码定位)

| 位置 | 现状 | 接入改造 |
|---|---|---|
| [api/controllers/console/__init__.py:76-85](../../../api/controllers/console/__init__.py) | `from .auth import (activate, data_source_bearer_auth, ..., oauth, oauth_server)` | 列表加 `sso` 一行 |
| [api/controllers/console/auth/oauth.py:131-142](../../../api/controllers/console/auth/oauth.py) | `_redirect_with_console_session(account, target_url)`: AccountService.login + 种 token cookie → 302 | **直接复用**,零改动 |
| [api/controllers/console/auth/oauth.py:282-328](../../../api/controllers/console/auth/oauth.py) | `_generate_account(provider, user_info, ...)`: openid/email 查或注册 Account + invite/banned/register 开关 | **直接复用**,provider=`"jd_sso"`,openid=ERP username |
| [api/libs/token.py:97/110/123](../../../api/libs/token.py) | `set_access_token_to_cookie` / `set_refresh_token_to_cookie` / `set_csrf_token_to_cookie` | 复用(已在 _redirect_with_console_session 调用) |
| [api/configs/feature/__init__.py](../../../api/configs/feature/__init__.py) | `SecurityConfig/AppExecutionConfig` 等 BaseSettings | 新增 `JdSsoConfig` 类 |
| [api/services/feature_service.py:164-174](../../../api/services/feature_service.py) | `SystemFeatureModel` 含 `enable_social_oauth_login/sso_enforced_for_signin` 字段 | 新增 `enable_jd_sso_login: bool = False` + `get_system_features` 里赋值 `dify_config.JD_SSO_ENABLED` |
| [web/app/signin/components/social-auth.tsx](../../../web/app/signin/components/social-auth.tsx) | 整页 `<a href={API_PREFIX + '/oauth/login/xxx'}>` + query 透传 invite_token/timezone/language | 照抄出 `jd-sso-auth.tsx`,按钮文案 from i18n |
| [web/app/signin/normal-form.tsx:77-92](../../../web/app/signin/normal-form.tsx) | 组合 `MailAndPasswordAuth/MailAndCodeAuth/SocialAuth/SSOAuth` 依据 systemFeatures 开关 | 加 `hasJdSsoLogin = systemFeatures.enable_jd_sso_login` 接入组合;`showORLine` 联并 |
| `web/features/system-features/types`(前端 SystemFeature 类型) | 已有 sso_enforced_for_signin 等 | 加 `enable_jd_sso_login` 字段 |
| web/i18n/en-US/login.ts(及各 locale) | `withGitHub/withGoogle/withSSO` 键 | 加 `withJdSso` 键并同步所有 locale |

## 范围

**在范围内:**

- 后端新增 `api/controllers/console/auth/sso.py`(thin adapter,两个端点:`GET /console/api/sso/login` 302 到 sso 登录页、`GET /console/api/sso/callback` 验票建账号签会话)
- 后端新增 `api/libs/jd_sso.py`(Gateway):`verify_ticket(ticket, url) -> SsoUserInfo`(httpx + `md5(appToken+time+ticket)` 签名;只封装协议,不含业务)
- 后端配置:`JdSsoConfig`(JD_SSO_ENABLED/KEY/TOKEN/APP_URL/COOKIE_NAME) + `SystemFeatureModel.enable_jd_sso_login`
- 前端新增 `jd-sso-auth.tsx` 组件 + `normal-form.tsx` 组合接入 + i18n 文案
- 账号绑定:ERP `username` 作 openid 存 `AccountIntegrate`,email 作为兜底匹配——由 `_generate_account` 自动处理
- 环境变量与 `.env.example` 文档;部署说明
- 为后续"合并到 h2o 子路径"预留的演进铺垫:sso 回调 URL 从 `request.url` 动态取、前端跳 sso 用 env 拼路径(不硬编码域名)、basePath 走配置——**不实现子路径本身**
- 后端单测:verify_ticket 签名/callback 流程(mock httpx)、invite_token 透传、account 绑定三情形(仅 openid/仅 email/冲突)

**不在范围内:**

- 下线邮箱密码登录/验证码登录(本期并存,sso 只是一种新增方式)
- 企业版 `sso_enforced_for_signin` 行为改造
- OIDC/SAML/OAuth2 标准协议接入(京东侧不支持,死路)
- 非 jd.com 域部署的 `sso_service_ticket` 方案二(将来演进预留,当前不实现)
- h2o.jd.com 子路径部署形态本身的迁移(涉及网关/basePath 等独立工作,不属于本需求)
- token 过期/登出后 ssa 侧主动失效(沿用既有 dify token TTL,不做 ssa 会话同步)

## 动机与边界

**动机**:AgentForge 面向京东内部用户,独立的 dify 账号体系是接入阻断;接 ssa 后用户登录零心智成本,且 ERP username/email 直接是身份锚,tenant 天然与 JoyID/组织架构对齐。

**边界**:

1. **域假设锁死 jd.com**:第一形态只支持 `agent-forge.jd.com` 及 `*.jd.com` 子域部署,不再支持任意自定义域名部署(那是 dify classic 的 capability,AgentForge 内网场景用不到)。
2. **凭证终身不进代码库**:`JD_SSO_KEY/JD_SSO_TOKEN` 走 env,DUCC 或部署平台注入;`.env.example` 只放键名与注释。
3. **登出行为保持 dify 本地**:dify 登出只清本地 token 不强制跳 ssa logout——sso cookie 是 ERP 一票通的,登出操作跨系统影响,本期不碰。
4. **账号合并策略保守**:openid(username)优先,email 兜底——不猜测手机号等不稳定字段;同一 ERP 换 email 后走 openid 匹配,同一 email 换 ERP 后走 email 匹配(与 GitHub/Google OAuth 同策略)。
5. **零侵入邮箱/OAuth 既有链路**:sso 只是新增一条登录路径,`login.py`(邮箱)与 `oauth.py`(GitHub/Google)代码零改动,sso 只在 `callback` 里做自己的事。

## 关键设计点

| 议题 | 选择 | 理由 |
|---|---|---|
| 端点命名 | `/console/api/sso/login` + `/console/api/sso/callback` | 与 oauth 的 `/oauth/login/<provider>` 保持形态一致;provider 固定 jd_sso,不入 URL |
| invite_token 透传 | ReturnUrl query 参数(编进 callback URL,ssa 原样回跳) | ssa 不带 OAuth state,ReturnUrl 原样重定向是官方保证;实测确认后写入 TRD |
| account openid | ERP `username`(即 pin,全小写规范化) | ssa 用户唯一身份最稳定;账号组/HRMD 的 personId 不透到账号系统 |
| email 兜底 | `RegisterService.get_account_by_email_with_case_fallback` | 用户换 ERP 不换 jd.com email 也能绑定,与 OAuth 一致 |
| 验票频率 | 仅 callback 一次,之后完全走 dify 本地 token | configcenter 是每次请求在线验票;dify 有自己的 token 体系不需要每请求打 ssa,降低成本 |
| 部署形态前置 | 阶段一 agent-forge.jd.com 独立域;阶段二保留合并 h2o 子路径的空间(代码零改动,仅 JoyID 加域名 + basePath) | 见对话决策"独立域名先行,后面可合并" |
| 测试环境 | 公用于凭据 `test3/347c...` + ssa.jdtest.net,开发期零申请先打通链路 | 官方语义 |

## 依赖

| 依赖项 | 状态 | 说明 |
|---|---|---|
| JoyID 开放平台申请 + agent-forge.jd.com 域名审批 | **前置外部依赖,必须在做 PRD 前发起** | 时效不可控,发单后阻塞生产验证,开发期用公用凭据绕过 |
| 用户态 OAuth 链路 `_generate_account/_redirect_with_console_session` | 已有 | 零改动复用 |
| libs/token cookie 三件套 | 已有 | 复用 |
| SocialAuth 组件前端样式模式 | 已有 | 复用 |
| [agent-service-api](./agent-service-api.md) 非用户态 API 认证 | 源头相同但路径独立 | 与 SSO 用户态登录不冲突 |
| 非 jd.com 域 `sso_service_ticket` 方案二 | 已知协议 | 演进预留 |

## 风险(TRD 阶段逐项回表)

| 风险 | 等级 | 缓解 |
|---|---|---|
| JoyID 域名审批时效不可控阻塞生产上线 | 高 | 立项后立即发单;开发/测试阶段用公用凭据 + jdtest 域名先打通;审批通过前生产也可以先用邮箱登录过渡 |
| ssa 回跳 URL query 是否完整保留(invite_token 透传)未实测 | 中 | TRD 阶段写最小验证脚本实测;如被剥 query 改用 cookie 或 state 参数名(sdk 3.0 文档有此实现) |
| sso.jd.local(内网 IP)在生产/CI 环境可达性 | 中 | 按部署环境注入不同 ssoAppUrl;healthz 加 ssa 连通性检查 |
| token 只在 callback 验一次,sso cookie 被用户清理后长效 token 仍可续期 | 低 | 接受——与 GitHub OAuth 同行为;敏感操作靠后续细粒度权限控制 |
| AppToken 泄漏后果 | 中 | 凭证托管部署平台;泄漏可轮换(签名只是 md5 证明持有方,最大风险是伪造用户) |
| GitHub/Google OAuth 继续启用和 sso 共存导致的账号合并冲突 | 低 | `_generate_account` 的 openid-first/email-fallback 语义天然覆盖;测试矩阵覆盖 |
