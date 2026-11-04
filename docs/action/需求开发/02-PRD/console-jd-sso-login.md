# Console 京东 SSO 登录 PRD

> 状态: 已确认 | 日期: 2026-10-31

## 关联文档

- 需求来源: [console-jd-sso-login](../01-需求池/console-jd-sso-login.md)
- 决策记录: [console-jd-sso-login-decisions](../10-决策记录/console-jd-sso-login-decisions.md)(决策 1: 验票频率已定;遗留 D-2~D-6 TRD 阶段收敛)
- TRD: [console-jd-sso-login-backend](../03-TRD/console-jd-sso-login-backend.md) / [console-jd-sso-login-frontend](../03-TRD/console-jd-sso-login-frontend.md)
- 任务拆解: [console-jd-sso-login](../07-任务拆解与排期/console-jd-sso-login.md)
- 前置(账号生命周期): 上游 dify 既有 `api/controllers/console/auth/{login,oauth}.py` 与 `RegisterService/AccountService`,本 PRD 零改动复用
- 前置(脱机登录态): [trigger-login-binding](./trigger-login-binding.md)、[login-state-forward](./login-state-forward.md)——解决"用户不在场"的运行时登录态,与本 PRD"用户在场"的控制台登录正交
- 外部参照(同协议实现): o2o/configcenter(NestJS) `src/modules/auth/auth.{guard,service}.ts`
- 官方协议: [SSO SDK 3.0版接入文档](https://joyspace.jd.com/pages/zSovxYW4CUVXpZh3q8dE)、[经典版接入文档](https://joyspace.jd.com/pages/K1kzMQvXhTVM0PSqoRrI)、[JoyID 开放平台接入指南](https://joyspace.jd.com/pages/mg3qbq38BnNkKgPgPxtX)

本文档是需求说明,不是当前代码事实。实现前以代码和测试为准。

## 1. 背景

AgentForge 面向京东内部用户。当前 dify 仅提供邮箱密码/验证码 + GitHub/Google OAuth 登录([login.py](../../../api/controllers/console/auth/login.py)、[oauth.py](../../../api/controllers/console/auth/oauth.py)),内部员工必须单独注册一套账号,这是平台在京东内网落地的直接阻断:用户不相容、身份与 ERP 组织架构脱钩。

京东内网统一认证是 `ssa.jd.com`(SSO SDK 3.0):用户在 `https://ssa.jd.com/sso/login` 登录后,统一认证向 `.jd.com` 域写入 cookie `sso.jd.com`(ticket),业务系统后端调 `GET {ssoAppUrl}/api/verifyTicket` 验票获用户 ERP 身份。**ssa 不支持标准 OIDC/OAuth2**(`/.well-known/openid-configuration` 302、`/oauth2/authorize` 404、SSO SDK 2.0 的 `oidc-client` 已被 3.0 废弃)——这是选择「cookie+verifyTicket 自研协议」而非「配一个 Generic OAuth provider」的决定性事实(实证记录已入 memory)。

**架构前提(按重要性排序):**

1. **dify 已有一套完整的账号/token 生命周期**:`_generate_account`(查/建/绑 Account + invite/banned/register 开关)与 `_redirect_with_console_session`(AccountService.login + 种 token cookie 三件套 + 302),见 [oauth.py:131-142](../../../api/controllers/console/auth/oauth.py) / [oauth.py:282-328](../../../api/controllers/console/auth/oauth.py)。**本需求不重建这套链路**,sso 只负责「把 ERP 身份翻译成 OAuthUserInfo 相同的形状」。
2. **sso 协议比 OAuth 少一步**(无 authorization code):sso 回跳 dify 时不带 code,直接在 `.jd.com` 父域写好 `sso.jd.com` cookie;dify callback 立即读 cookie 验证。sso 回调 URL 即 dify 自己的 callback,不需要再做 code → token 交换。
3. **AppKey/AppToken 是 JoyID 平台申请的应用凭证,不进代码库**:走 env(`JD_SSO_KEY/JD_SSO_TOKEN`),测试环境可用公用凭据(`test3/347c...`),与生产隔离。configcenter 同款做法(其凭证存 DUCC)。
4. **不照搬 configcenter 的"每请求在线验票"模式,但也不止步于"callback 验一次"**:configcenter 无本地 token 体系,只好每个 API 请求都打一次 ssa;dify 有自己的 JWT 生命周期,sso 在 callback 验票后,**后续续期点(refresh-token)做第二次在线验票**,其余时间走本地 token。官方 SSO SDK 3.0 的默认语义佐证该设计:拦截器每请求拦截但**本地缓存 30 分钟**(`sso.cacheTime=1800`)且**ssa 故障时本地降级**(`sso.enableDegrade=true`)——即官方下线延迟窗口就是"缓存时长量级"而非 T+0。dify 的 access_token TTL 60min 与官方 30min 同量级,等同对齐(见决策记录)。

## 2. 目标

1. 用户在 `https://agent-forge.jd.com/signin` 看到「京东 SSO 登录」按钮,点击后**无需任何输入**,跳转 ssa 完成认证,回跳后直接进入 dify 工作台。
2. **身份与账号系统对齐**:sso 登录的用户自动落到 dify 现有 `Account`/`AccountIntegrate` 模型——ERP `username` 作 openid(provider=`jd_sso`),email 作兜底合并,可绑定既有邮箱账号。
3. **并存不冲突**:sso 开启后,邮箱密码/验证码/GitHub/Google 各登录方式照常可用;sso 未开启时前端不渲染新按钮,后端端点返回 400——**对现有部署行为零改变**。
4. **部署形态可演进**:当前固定 agent-forge.jd.com 独立域,后续合并到 h2o.jd.com 子路径部署时,登录代码零改动,只需 JoyID 平台加域名 + 部署层 basePath 调整。

## 3. 用户故事

**US-1 既有邮箱账号用户首次用 SSO 登录(绑定)**
张三之前用邮箱 `zhangsan@jd.com` 注册过 dify(密码账号)。今天他进 agent-forge.jd.com/signin 点「京东 SSO 登录」→ 跳 ssa → 他已入 ssa(或输入一次 ERP 密码)→ 回跳 dify callback,后端从 cookie 取 ticket 验票,`_generate_account` 按 email 匹配到他的账号,**自动把 `(provider="jd_sso", open_id="zhangsan")` 写到 AccountIntegrate** → 签 dify token → 302 到工作台。
**验收**:张三看到工作台;DB `accounts` 不变(同一个),`account_integrates` 新增一行;`password` 字段不清空,下次他仍可用邮箱密码登录。

**US-2 全新用户首次 SSO 登录(自动注册)**
李四从来没用过 dify。点「京东 SSO 登录」→ ssa 回跳 → `_generate_account` 按 username 和 email 都查不到 → 用 email 注册新账号(`RegisterService.register(email, name=用户名, password=None, open_id=username, provider="jd_sso")`)→ 自动创建 owner tenant → 签 token → 302 工作台。
**验收**:李四自动落地;DB `accounts` + `account_integrates` + owner tenant 各新增一行;**无需人工审批**;`is_allow_register` 系统开关关闭时,李四被重定向到 `/signin?message=Invalid email or password`(沿用 OAuth 行为一致)。

**US-3 已绑定 sso 用户再次登录(直达)**
王五 US-1/US-2 流程已建立过 `(jd_sso, wangwu)` 绑定。今天点登录按钮 → 验票成功 → `Account.get_by_openid("jd_sso", "wangwu")` 直接命中 → 跳过 email 匹配/注册分支 → 302 工作台。
**验收**:整个流程从点按钮到工作台 ≤ 2 秒(本地网环境下,含 ssa 验票 ~200-300ms);**不**做 email 查询零效查询。

**US-4 invite 链接 + SSO 登录**
赵管理员给张三发了租户邀请链接 `/signin?invite_token=XXX`。张三打开链接 → 点「京东 SSO 登录」→ **invite_token 必须透传**过 ssa 回跳 → callback 里走 oauth.py 既有的 invite 分支(注册→关联 Account→`/signin/invite-settings` 继续)→ 完成入伙。
**验收**:invite_token 能穿过 ssa 登录回跳(query 原样保留是 SSO 协议保证,TRD 阶段需实测固化);邀请要求 email 校验仍生效(邀请 email ≠ sso 返回 email 时返错误页)。

**US-5 登录失败路径**
- A. 用户没登录 ssa(回跳带着回跳 URL 走到 callback 但无 `sso.jd.com` cookie):**不会出现**——ssa/login 页面本身就强交互,用户必须登录完成才会被 302;只有 ssa 处理中抛错时才可能,此时按通用 400 处理。
- B. 用户 cookie 过期后**直接访问** `agent-forge.jd.com/xxx`(token 也失效):前端 ajax 401 → 前端正常跳 `/signin`,用户自己点登录按钮——与现有 GitHub/Google OAuth 行为一致。
- C. callback 验票失败(ticket 伪造/过期):后端 `verify_ticket` 返回 REQ_FLAG=false → 302 到 `/signin?message=SSO 登录失败,请重试`。
- D. 账号 `status=BANNED`:沿用 oauth.py 既有分支 → `/signin?message=Account is banned.`
**验收**:四类失败都落到 `/signin?message=...` 统一错误页,不泄漏内部错误细节;验票失败有告警日志(不带明文 cookie)。

4. **不照搬 configcenter 的"每请求在线验票"模式,但也不止步于"callback 验一次"**:configcenter 无本地 token 体系,只好每个 API 请求都打一次 ssa;dify 有自己的 JWT 生命周期,sso 在 callback 验票后,**后续续期点(refresh-token)做第二次在线验票**,其余时间走本地 token。官方 SSO SDK 3.0 的默认语义佐证该设计:拦截器每请求拦截但**本地缓存 30 分钟**(`sso.cacheTime=1800`)且**ssa 故障时本地降级**(`sso.enableDegrade=true`)——即官方下线延迟窗口就是"缓存时长量级"而非 T+0。dify 的 access_token TTL 60min 与官方 30min 同量级,等同对齐(见决策记录)。

**US-6 开关关闭的部署行为不变**

`JD_SSO_ENABLED=false`(默认)的部署:
- 前端 `systemFeatures.enable_jd_sso_login === false` → signin 页面不渲染「京东 SSO 登录」按钮;
- 后端 `/console/api/sso/login` 和 `/sso/callback` 被直接访问时返回 `400 SSO login is not enabled`;
- 其他所有登录方式行为与 v1.9.0 上游逐字节一致。
**验收**:这条是回归测试 case——把上游的邮箱/OAuth E2E 用例在 `JD_SSO_ENABLED=false` 下重跑一遍,零差异。

**US-7 jd_sso 绑定用户的续期二次验票**

李四 US-2 登录成功,access_token(60min)到期 → 前端自动调 `POST /console/api/refresh-token`。后端识别"这个 account 绑定了 `jd_sso`":
- **sso cookie 仍存在且验票通过** → 照常签发新 access_token;
- **sso cookie 不在或 verify_ticket 明确返回无效** → 401,前端跳 `/signin?message=SSO 登录已过期,请重新登录`;
- **ssa 网络故障/超时**(5xx/超时/连接拒绝)→ 降级放行 + 告警日志(fail-open,对齐官方 SDK `enableDegrade=true` 语义)——ssa 大面积故障不应把全站用户踢出去。
**验收**:邮箱/OAuth 账号(无 `jd_sso` 绑定)的 refresh 行为与上游逐字节一致;jd_sso 账号在上述三场景下表现如上。

## 4. 功能需求(Function Requirements)

### FR-1 后端配置

在 [api/configs/feature/__init__.py](../../../api/configs/feature/__init__.py) 新增:

```python
class JdSsoConfig(BaseSettings):
    JD_SSO_ENABLED: bool = Field(default=False, description="Enable JD SSO login via ssa.jd.com")
    JD_SSO_KEY: str = Field(default="", description="AppKey issued by JoyID platform")
    JD_SSO_TOKEN: str = Field(default="", description="AppToken used as MD5 sign secret; never log")
    JD_SSO_APP_URL: str = Field(default="", description="ssoAppUrl; prod http://ssa.jd.local, test https://ssa.jdtest.net")
    JD_SSO_COOKIE_NAME: str = Field(default="sso.jd.com", description="SSO ticket cookie name")
    JD_SSO_LOGIN_URL: str = Field(default="https://ssa.jd.com/sso/login", description="SSO login page URL")
```

`JD_SSO_ENABLED=true` 但 `KEY/TOKEN/APP_URL` 任一为空 → **优雅降级**(决策 D-7):服务正常启动;`SystemFeature.enable_jd_sso_login === false`(由后端 `JD_SSO_ENABLED and KEY and TOKEN and APP_URL` 四元组判定,见 backend TRD §3.5);sso.py 端点调用返回 400;前端按钮不出现——JD SSO 是可选登录方式而非平台运行依赖,配置错误不砸整站。启动 `WARNING` 日志一行(不带明文凭证)提示管理员"JD SSO enabled but missing credentials"。

### FR-2 验票 Gateway(单一职责)

新增 `api/libs/jd_sso.py`(薄 Gateway,见 PoEAA 规则:外部协议封装,不含业务):

```python
@dataclass
class JdSsoUserInfo:
    username: str   # ERP 员工账号(pin),openid
    email: str      # {username}@jd.com 或 ssa 返回 email
    fullname: str   # 中文全名
    # 其他字段按 ssa 返回透传,最小使用

def verify_ticket(ticket: str, request_url: str) -> JdSsoUserInfo:
    """
    调 {ssoAppUrl}/api/verifyTicket 验票。
    ticket 为空/伪造 → raise SsoTicketInvalidError
    网络/ssa 侧异常 → raise SsoServiceError
    超时:3s (连接) / 10s (读)
    """
```

签名:`sign = md5(appToken + str(timestamp) + ticket).hexdigest().lower()`(参照 configcenter `auth.service.ts:34-40`)。

### FR-3 后端控制器

新增 `api/controllers/console/auth/sso.py`(thin adapter,业务全部在 libs/Service):

**`GET /console/api/sso/login`**——302 到 sso 登录页:

```
query: invite_token? / timezone? / language?
flow:
  if not JD_SSO_ENABLED: return {"error": "SSO login is not enabled"}, 400
  state = encode({invite_token?, timezone?, language?})  # 复用 libs/oauth.encode_oauth_state? 
  callback = dify_config.CONSOLE_API_URL + "/console/api/sso/callback?state=" + state
  return redirect(JD_SSO_LOGIN_URL + "?ReturnUrl=" + quote(callback))
```

**`GET /console/api/sso/callback`**——回跳处理:

```
query: state?
cookies: sso.jd.com(由 JD_SSO_COOKIE_NAME 指定)
flow:
  if not JD_SSO_ENABLED: return {"error": "SSO login is not enabled"}, 400
  ticket = request.cookies.get(cookie_name)
  if not ticket: return redirect(f"{CONSOLE_WEB_URL}/signin?message=SSO 登录失败,请重试")
  try:
      user_info = verify_ticket(ticket, request.url)
  except SsoTicketInvalidError:
      return redirect("/signin?message=SSO 登录失败,请重试")
  oauth_user = OAuthUserInfo(id=user_info.username.lower(), name=user_info.fullname, email=user_info.email)
  # 以下与 oauth.py OAuthCallback.get 完全一致的处理:
  account, oauth_new_user = _generate_account("jd_sso", oauth_user, timezone=..., language=...)
  ... invite/banned/PENDING 分支复用 ...
  return _redirect_with_console_session(account, target_url)
```

**复用点**(零改动):`from .oauth import _generate_account, _redirect_with_console_session, _get_redirect_target, _validated_timezone, _validated_language`;`from libs.oauth import OAuthUserInfo`。

**注册**:[api/controllers/console/__init__.py:76-85](../../../api/controllers/console/__init__.py) 的 `from .auth import (...)` 列表加 `sso`。

### FR-4 系统特性开关

[api/services/feature_service.py:164-174](../../../api/services/feature_service.py):

- `SystemFeatureModel` 新增 `enable_jd_sso_login: bool = False`
- `FeatureService.get_system_features()` 中 `system_features.enable_jd_sso_login = dify_config.JD_SSO_ENABLED and bool(dify_config.JD_SSO_KEY)`

(第二项是双保险:开关开但凭证未配的部署暴露为 false,前端按 false 渲染,避免引导用户点一个注定失败的按钮)

### FR-5 前端 SSO 登录组件

新增 `web/app/signin/components/jd-sso-auth.tsx`,照 [social-auth.tsx](../../../web/app/signin/components/social-auth.tsx) 模式:

```tsx
<a href={`${API_PREFIX}/sso/login?${invite_token & timezone & language}`}>
  <Button className="w-full">
    <Lock01 ... />{t(($) => $.withJdSso, { ns: 'login' })}
  </Button>
</a>
```

**纯整页跳转,不走 axios/fetch**(见 web/CLAUDE.md "不绕过共享 transport" 反例——本场景是登录跳转非 API 调用)。

### FR-6 前端组合接入

[web/app/signin/normal-form.tsx:77-92](../../../web/app/signin/normal-form.tsx):

- `const hasJdSsoLogin = Boolean(systemFeatures.enable_jd_sso_login)`
- `showORLine` 联并 `hasJdSsoLogin`
- 在 SocialAuth 渲染块旁插入 `{hasJdSsoLogin && <JdSsoAuth />}`(放 SocialAuth 之后、SSOAuth 之前,保持邮箱登录始终是首要位置)
- 前端 SystemFeature 类型(`web/features/system-features/types.ts` 或同等位置)同步加字段

### FR-7 i18n

`web/i18n/en-US/login.ts` 及**全部** locale 都加:

```ts
withJdSso: '京东 SSO 登录',  // zh-Hans
withJdSso: 'Login with JD SSO',  // en-US
```

(其他 locale 用语言对应翻译;至少 en-US/zh-Hans/ja-JP 三个主要 locale 手动给,其他 locale 回落 en)

### FR-8 账号绑定语义

- `provider = "jd_sso"`(沿用 `AccountIntegrate.provider` 字段)
- `open_id = sso.username.lower()`:sso 返回的 ERP pin 可能有大写(经典版文档明确提过"有些用户账号是大写的,如 BJCHYA"),统一小写化做规范化,避免 `ZhangSan`/`zhangsan` 变成两个账号
- **不做** `LoginContext.getNick()` 的 nickname 绑定(长度/编码不稳定),email 是可信合并字段,openid 是稳定主键

### FR-9 续期二次验票(对齐官方 30min 缓存窗口)

在 [api/controllers/console/auth/login.py](../../../api/controllers/console/auth/login.py) `RefreshTokenApi.post()` 末尾(签发新 token 之前)加一个可选分支:

```
触发条件(全部 AND):
  - dify_config.JD_SSO_ENABLED
  - 当前 account 存在 provider="jd_sso" 的 AccountIntegrate 绑定

行为:
  ticket = request.cookies.get(JD_SSO_COOKIE_NAME)
  if not ticket: raise 401 SSO 登录已过期,请重新登录
  try: verify_ticket(ticket, request.url)
  except SsoTicketInvalidError: raise 401 SSO 登录已过期,请重新登录
  except (SsoServiceError, httpx.Timeout, network errors):
      log.level("warn")  # 降级放行 + 告警(fail-open,对齐官方 enableDegrade)
      pass
```

**不触发本分支的账号**(邮箱密码/验证码/GitHub/Google):refresh 行为与上游逐字节一致。

### FR-10 演进预留(成本≈0)

为后续「合并到 h2o.jd.com 子路径」留的接口,**本期不写代码、只写约束**:

1. sso.py 中 callback URL 构造必须用 `dify_config.CONSOLE_API_URL + path`,**禁止**在代码里拼 `https://agent-forge.jd.com` 这类硬编码域名
2. 前端 jd-sso-auth.tsx 用 `API_PREFIX` 拼接,禁止写绝对域名
3. TRD 评审时把这 2 条列进 checklist

## 5. 端到端时序(高层)

**US-1/US-2 首次 SSO 登录(典型流程)**:

```
[Browser] /signin → 点「京东 SSO 登录」 
    ↓  <a href="/console/api/sso/login?invite_token=...">
[Console] GET /sso/login → 302 → ssa.jd.com/sso/login?ReturnUrl=<callback>
    ↓
[ssa.jd.com] 用户输 ERP 密码(首次) → 验 MVP → 种 .jd.com cookie(sso.jd.com=ticket) → 302 回 callback
    ↓
[Console] GET /sso/callback?state=...
    ↓ cookie 自带 sso.jd.com
    ├─ verify_ticket(ticket, request.url) → { username, email, fullname }
    ├─ OAuthUserInfo(id=username.lower(), name=fullname, email=email)
    ├─ _generate_account("jd_sso", user_info, ...)
    │     ├─ Account.get_by_openid  → 已有 → 返回
    │     ├─ get_account_by_email   → email 匹配 → 绑定 openid
    │     └─ 都无 → RegisterService.register + create_owner_tenant
    ├─ AccountService.login(account) → access_token + refresh_token + csrf_token
    └─ set_*_to_cookie + 302 → CONSOLE_WEB_URL
[Browser] 落在 /apps(默认工作台) 
```

**US-5-C 验票失败**:

```
GET /sso/callback → verify_ticket 返回 REQ_FLAG=false
    ↓
302 → /signin?message=SSO%20登录失败,请重试
[Browser] signin 页顶部 banner 显示 message(沿用现有 message query 渲染逻辑)
```

## 6. 非功能需求

| 类别 | 要求 |
|---|---|
| **安全** | `JD_SSO_TOKEN` 是签名密钥,环境变量注入;**禁止**落日志、异常堆栈、Sentry(业务异常 catch 层显式不带 config 值) |
| **安全** | 验票响应中 `REQ_DATA` 的用户信息不落入 INFO 级日志(可打 DEBUG 且脱敏:仅 username 前 3 位 + `***`) |
| **安全** | cookie `sso.jd.com` 的明文不许返回给前端、不许入任何 storage;dify 自己签的 token 走 `libs/token.py` 既有 cookie(httpOnly + Secure + SameSite=Lax,与 OAuth 完全同行为) |
| **安全** | `verify_ticket` 强制超时(连接 3s / 读 10s),失败按 SsoServiceError 处理,不允许挂起 |
| **性能** | callback 全链路 ≤ 1s(ssa 内网同机房,P95);超过则告警,不阻塞用户重试 |
| **多租户** | 沿 RegisterService 语义:新账号自动 create_owner_tenant;toggle `is_allow_register` 时拒绝新注册(返 message) |
| **部署** | `agent-forge.jd.com` 是生产部署域假设;`JD_SSO_APP_URL` 按环境注入(国内线上 `http://ssa.jd.local`/预发 `https://beta-ssa.jd.com/`/测试 `https://ssa.jdtest.net/`),不写代码常量 |
| **可用性** | `sso.jd.local` 不可达时 callback 明确拒绝(不静默 fallback 到邮箱登录,避免用户以为"系统提示邮箱错误其实是 sso 挂了") |
| **演进** | 见 FR-9:代码中不硬编码任何域名,为 h2o 合并留口 |

## 7. 验收标准

| # | 场景 | 通过标准 |
|---|---|---|
| AC-1 | JD_SSO_ENABLED=true + 已登录 ssa 的测试域用户点登录按钮 | 302 → ssa → 回 callback → 302 工作台,DB 有 `(jd_sso, username)` 绑定 |
| AC-2 | 新用户 SSO 首次登录 | 自动注册 + 自动建 owner tenant + 302 到 /apps;`is_allow_register=false` 时 302 到 `/signin?message=Invalid email or password` |
| AC-3 | 既有邮箱账号 + email 相同 | 同账号绑定 openid,`password` 字段清空与否保持原值(不清空) |
| AC-4 | JD_SSO_ENABLED=true 但缺 KEY/TOKEN | 后端 GET `sso.py` 端点返回 400(`/sso/login` / `/sso/callback` 双 GET);`systemFeatures.enable_jd_sso_login === false`;前端按钮不出现 |
| AC-5 | JD_SSO_ENABLED=false | 所有 sso 端点 400;前端 0 渲染差异;邮箱/OAuth 行为与上游逐字节一致(回归用例) |
| AC-6 | invite_token=XXX + sso 登录 | invite_token 透传到 callback;email 匹配时走 invite 分支到 invite-settings;email 不匹配时 `/signin?message=This invitation was sent to another account.` |
| AC-7 | 伪造 cookie(不合法 ticket) | callback 302 到 `/signin?message=SSO 登录失败,请重试`;后端 WARN 日志一行,无明文 ticket 落 log |
| AC-8 | 账号 `status=BANNED` | `/signin?message=Account is banned.`(复用 OAuth 行为) |
| AC-9 | ERP username 大写(`BJCHYA`)| openid 存储 `bjchya`;同一大小写不同 ERP 用户共用一个 Account(与上游 OAuth email 匹配语义一致) |
| AC-10 | verify_ticket 超时(10s) | callback 返 302 message;不长时间挂起;告警触发 |
| AC-11 | 邮箱密码登录 + sso 登录同一用户交替使用 | 都能正常登录到同一 Account(由 AccountIntegrate 联结) |
| AC-12 | 单测覆盖 verify_ticket 签名 | 给定 token+ticket+time 与 configcenter 产出 sign 一致(字节相等) |
| AC-13 | JD_SSO_ENABLED=true + jd_sso 绑定账号的 refresh-token | sso cookie 完好 → 照常签发;cookie 缺失/无效 → 401 `message=SSO 登录已过期,请重新登录`;ssa 网络故障 → 放行 + WARN 告警日志 |
| AC-14 | JD_SSO_ENABLED=true + 邮箱密码账号(无 jd_sso 绑定)的 refresh-token | 无 sso cookie 也照常续期(不触发 sso 验票分支) |

## 8. 边界(Out of Scope)

下列明确**不做**:

- 上线 GitHub/Google 登录(保留为上游既有;即便 sso 开启两者并存)
- 邮箱密码登录下线/弱密码策略变更
- 企业版 `sso_enforced_for_signin` / `sso_enforced_for_signin_protocol` 的任何改造
- **每次请求在线验票**(configcenter 的做法):dify 已有 JWT token 体系,sso 只在 callback 验一次
- **ssa 登出联动**(dify 登出不跳 ssa/logout;ssa 登出也不通知 dify——接受 token TTL 引起的时序差,复用 OAuth 同行为)
- 「方案二 `sso_service_ticket`」非 jd.com 域部署支持(本期固定 jd.com 域;扩展口保留但不实现)
- OIDC/SAML/OAuth2 标准协议接入(不适用,验证过无三端点)
- 子路径部署形态(h2o.jd.com/dify/)的实际迁移工作(实现 basePath、网关转发等;FR-9 只是代码铺垫)
- 密保策略(MFA、设备指纹等京东侧能力)接入
- 账号自助解绑 jd_sso provider 的 UI(第一期不放,解绑需走管理后台 SQL 操作——同 GitHub/Google OAuth 现状)

## 9. 依赖与前置

| 依赖 | 状态 | 说明 |
|---|---|---|
| **JoyID 开放平台 AppKey/AppToken 申请** | **外部阻塞,PRL 前必须发单** | https://am.jd.com/page/access/staff/sso →「员工账号 SSO 接入」→ 能力类型「ssa 内网统一登录页」→ 域名 agent-forge.jd.com |
| **域名 agent-forge.jd.com / agent-forge.jdtest.net 可注册并解析到部署机** | **外部依赖,需与域名申请流程同步推进** | 原 dify.jd.com / dify.jdtest.net 双域名均已被他团队真实占用,改用 agent-forge(品牌与 AgentForge 目标形态一致);当前状态:jd.com 侧 GSLB 已挂名但无后端(可发起接管申请),jdtest.net 侧完全空待注册——两者均不阻塞 |
| RegisterService / AccountService / TenantService | 已完成 | 零改动复用 |
| lib/oauth.py 的 `OAuthUserInfo/encode_oauth_state` 工具 | 已完成 | 复用 |
| oauth.py 的 `_generate_account/_redirect_with_console_session/...` | 已完成 | **零改动复用**(方案核心) |
| 前端 SocialAuth 组件样式 | 已完成 | 模式套用 |
| libs/token.py 三件套 | 已完成 | 复用 |
| 测试公用凭据 test3/347c... | 已有 | 开发期零申请使用 |
| 本机/部署的 `*.jd.com` DNS 解析 | 需部署侧准备 | `agent-forge.jd.com`、`agent-forge.jdtest.net` 均需解析 |

## 10. 风险

| 风险 | 等级 | 缓解 |
|---|---|---|
| JoyID 审批时效不可控 | **高** | 立项当天发起;开发/测试用公用凭据 + jdtest 域并行;审批前生产可临时开邮箱登录兜底 |
| ssa 回跳时 query(state/invite_token) 是否完整保留,未实测 | 中 | TRD 阶段写最小实测脚本(公用凭据 + 我自己 jdtest 域名手动登录);如被剥 query 改用 cookie 方式存 state |
| ERP username 的稳定性(转部门/离职后是否复用)| 中 | 与京东其他内部应用保持一致(policy 是 ERP 唯一+不可复用);以 email 为辅匹配抵消风险 |
| AppToken 泄漏 → 可伪造任意用户身份 | 高 | 凭证走部署平台/DUCC 托管;泄漏可即时轮换;签名是 md5 弱算法,**不把它当高保密保证**,只是京东侧防滥用 |
| 邮箱账号 + sso 首次绑定后,用户改邮箱导致 email 匹配路径丢失 | 低 | openid 仍是主路径(JD SSO);email 仅是合并辅助,用户自己管理账号的邮箱字段即可 |
| email 合并触发的身份冒用(攻击者注册 `victim@jd.com` 邮箱账号绑定自己 ERP) | 中 | **sso 账号本身**验证了 ERP 身份;风险在"先有的邮箱账号",邮箱校验现有注册流程已要求邮件验证码——由上游 login.py 邮箱验证负责,本 PRD 不重复加固 |
| 大写 ERP username 造成双账号分离 | 中 | FR-8 强制小写化;历史账号如果已经按大写入库,首次 sso 登录做 openid 查询时 make lowercase fallback;测试矩阵覆盖 |

## 11. 里程碑

任务拆解落到 [07-任务拆解与排期/console-jd-sso-login.md](../07-任务拆解与排期/console-jd-sso-login.md)(实现前补齐)。PRD 阶段不做细分迭代,粗略锚点:

| 里程碑 | 内容 | 出口 |
|---|---|---|
| M1 | JoyID 申请 + 后端 sso.py + JdSsoConfig + 单测 | 开发环境(公用凭据)能走通完整登录流(curl 模拟 cookie) |
| M2 | 前端按钮 + i18n + SystemFeature 接入 + 单测 | 本地 jdtest 域浏览器全链路跑出 |
| M3 | 生产部署 + JoyID 审核通过后用生产凭证上线 | 真用户 ERP 登录能落到工作台,日志无泄漏 |

## 相关决策

- [决策 1: ssa 验票频率 — callback 一次 + refresh 续期第二次,不做每请求验票](../10-决策记录/console-jd-sso-login-decisions.md#决策-1-ssa-验票频率--callback-一次--refresh-续期第二次不做每请求验票)(对齐官方 SSO SDK 3.0 cacheTime=1800s + enableDegrade 语义)
- **用户在场登录 ≠ 脱机登录态绑定**:本 PRD 只解决"用户在场通过浏览器登录 dify 自己";运行时(agent / tool 调第三方)需要的登录态见 [trigger-login-binding](./trigger-login-binding.md) 与 [service-api-login-binding](../01-需求池/service-api-login-binding.md)——两套机制**不共享凭证、不共享存储**,sso 登录的用户登录 token 本身**不**被 agent 复用。✅ 避免过度设计
- **账号合并策略沿用上游 OAuth 语义**:openid-stable, email-fallback(见 [oauth.py:273-279](../../../api/controllers/console/auth/oauth.py) `_get_account_by_openid_or_email`)——不新发明身份方案
