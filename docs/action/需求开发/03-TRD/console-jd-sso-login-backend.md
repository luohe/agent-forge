# Console 京东 SSO 登录 — 后端 TRD

> 状态: 草稿 | 日期: 2026-10-31

## 关联文档

- 需求来源: [console-jd-sso-login](../01-需求池/console-jd-sso-login.md)
- PRD: [console-jd-sso-login](../02-PRD/console-jd-sso-login.md)(基线: 7 US / 10 FR / 14 AC)
- 前端 TRD: [console-jd-sso-login-frontend](./console-jd-sso-login-frontend.md)
- 任务拆解: [console-jd-sso-login](../07-任务拆解与排期/console-jd-sso-login.md)
- 决策记录: [console-jd-sso-login-decisions](../10-决策记录/console-jd-sso-login-decisions.md)(决策 1: 验票频率;D-2~D-7 本文档 §3.9 收敛)
- 参照(账号生命周期复用): [oauth.py](../../../api/controllers/console/auth/oauth.py) `_generate_account` / `_redirect_with_console_session`
- 参照(协议实现): o2o/configcenter `src/modules/auth/auth.service.ts`(verifyTicket 签名协议)
- 官方协议: [SSO SDK 经典版](https://joyspace.jd.com/pages/K1kzMQvXhTVM0PSqoRrI) §5 非 Java HTTP 接口 / [SSO SDK 3.0](https://joyspace.jd.com/pages/zSovxYW4CUVXpZh3q8dE) / [JoyID 平台](https://joyspace.jd.com/pages/mg3qbq38BnNkKgPgPxtX)

本文档是技术方案,不是当前代码事实。实现前以代码和测试为准。

## 概述

为 console 新增京东统一认证登录后端:**薄控制器 + 薄 Gateway + 复用既有 OAuth 后半段**,不引入新表、不动既有登录链路、不改 token/cookie 体系。

- `sso.py` 仅两个端点(302 跳转 / callback),业务全部落在 `services/jd_sso_service.py`;
- 账号生命周期完全由 oauth.py 的 `_generate_account` 处理——sso 只提供 `OAuthUserInfo` 形状的"用户翻译结果";
- 续期二次验票(决策 1)以**前置 guard** 挂在既有 `RefreshTokenApi.post()`,不侵入 `AccountService.refresh_token` 主链路;
- 无数据模型变更——`AccountIntegrate` 表(provider/open_id)天然承载绑定,与 GitHub/Google OAuth 同表同语义;
- 配置扩展进既有 `AuthConfig` 类(字段与 GITHUB/GOOGLE 同等身份),不新造独立 Config 类。

## 模块结构

**新增文件:**

| 文件 | 角色 |
|---|---|
| `api/controllers/console/auth/sso.py` | Thin adapter:`GET /console/api/sso/login`(302 ssa 登录页)、`GET /console/api/sso/callback`(验票→建账号→签会话→302);业务全部委托 service |
| `api/libs/jd_sso.py` | Gateway(协议封装):`verify_ticket()` + `JdSsoUserInfo` + `SsoTicketInvalidError` / `SsoServiceError`;**不含业务、不依赖 db、不做日志** |
| `api/services/jd_sso_service.py` | Service:用户信息翻译(JdSsoUserInfo → OAuthUserInfo)、`is_jd_sso_bound(account_id)`、`assert_refresh_ticket_valid(refresh_token, request)`(决策 1 续期 guard) |
| `api/tests/unit_tests/libs/test_jd_sso.py` | Gateway 单测(签名一致性、错误映射、超时) |
| `api/tests/unit_tests/controllers/console/auth/test_sso.py` | 控制器单测(login/callback) |
| `api/tests/unit_tests/services/test_jd_sso_service.py` | Service 单测(refresh guard 四分支) |

**修改文件:**

| 文件 | 变更 | 原因 |
|---|---|---|
| [api/configs/feature/__init__.py](../../../api/configs/feature/__init__.py) | `AuthConfig` 新增 6 个 `JD_SSO_*` 字段 | 配置挂到既有认证主题类 |
| [api/services/feature_service.py](../../../api/services/feature_service.py):164 | `SystemFeatureModel` 加 `enable_jd_sso_login: bool = False`;`get_system_features()` 赋值 | PRD FR-4 |
| [api/controllers/console/__init__.py](../../../api/controllers/console/__init__.py):76 | `from .auth import (...)` 列表加 `sso` | 路由注册 |
| [api/controllers/console/auth/login.py](../../../api/controllers/console/auth/login.py) `RefreshTokenApi.post()` | 在 `AccountService.refresh_token()` 调用**前**插入 2~4 行 guard | 决策 1 续期守卫 |
| `.env.example`(docker/api 按现有惯例) | 6 个 `JD_SSO_*` 键 + 注释 | 部署自文档 |

**零改动(本需求核心设计约束):**

- [api/controllers/console/auth/oauth.py](../../../api/controllers/console/auth/oauth.py)——`_generate_account/_redirect_with_console_session` 原样复用
- [api/controllers/console/auth/login.py](../../../api/controllers/console/auth/login.py) `LoginApi/EmailCodeLoginApi`——邮箱链路零改动
- [api/libs/token.py](../../../api/libs/token.py)、`RegisterService/AccountService/TenantService` 主链路——零改动(仅 `AccountService` 新增一个 1 行公共方法)
- `account_integrates` 表(已有 `unique_provider_open_id` 约束)与 Alembic——**本期零迁移**
- `is_allow_register` 等既有开关——sso 注册走同一开关管控

## 核心设计

### 3.1 配置(`AuthConfig` 扩展,PRD FR-1 落地)

在 `api/configs/feature/__init__.py` 的 `AuthConfig`(原 OAuthConfig,含 GITHUB/GOOGLE_CLIENT_ID/SECRET,主题已是"authentication + 外部 IdP 凭证")尾部追加:

```python
    JD_SSO_ENABLED: bool = Field(default=False, description="Enable JD SSO login via ssa.jd.com")
    JD_SSO_KEY: str = Field(default="", description="AppKey issued by JoyID platform")
    JD_SSO_TOKEN: str = Field(default="", description="AppToken (MD5 sign secret); never log")
    JD_SSO_APP_URL: str = Field(default="", description="ssoAppUrl; prod=http://ssa.jd.local, pre=https://beta-ssa.jd.com, test=https://ssa.jdtest.net")
    JD_SSO_COOKIE_NAME: str = Field(default="sso.jd.com", description="SSO ticket cookie name")
    JD_SSO_LOGIN_URL: str = Field(default="https://ssa.jd.com/sso/login", description="SSO 登录页 URL(按 env 覆盖)")
```

**为什么不单列 `JdSsoConfig`**:AuthConfig 注释已明示 "Changed from OAuthConfig to AuthConfig",即上游已将此类收敛为认证主题;JD SSO 字段与 GITHUB/GOOGLE 同形态(开关 + IdP 凭证),并列放入不增组合面。

**缺配行为(决策 D-7,优雅降级)**:`JD_SSO_ENABLED=true` 但 `KEY/TOKEN/APP_URL` 任一空 → **不**启动 raise(与早期草案不同),服务正常起来;`SystemFeature.enable_jd_sso_login` 四元组判定返 `false`(见 §3.5),sso.py 端点对任何请求统一 400 返回 `{"error":"SSO login is not configured"}`;启动时打一条 `WARNING'JD SSO enabled but missing KEY/TOKEN/APP_URL'`(**不带明文凭证**)。dify 已有 field_validator raise 先例,但 JD SSO 是可选登录方式而非平台运行依赖,**避免配置错误砸整站**。

### 3.2 `libs/jd_sso.py` — Gateway(PRD FR-2 落地)

分层定位(PoEAA Gateway):**只封装京东 ssa 协议,不含任何业务/数据库依赖**。单独建 httpx client,不与 `libs/oauth.py:23` 的 `_http_client` 共享(公网 OAuth 端与京东内网端的 SSL/DNS/连接池策略不同,避免互染):

```python
@dataclass(frozen=True)
class JdSsoUserInfo:
    username: str    # REQ_DATA.username(ERP pin,可能大写)
    email: str       # REQ_DATA.email
    fullname: str    # REQ_DATA.fullname(中文)

class SsoTicketInvalidError(Exception): ...  # REQ_FLAG=false — 票据无效/过期
class SsoServiceError(Exception): ...        # 网络/非 2xx/超时 — 服务不可达

def verify_ticket(ticket: str, request_url: str) -> JdSsoUserInfo:
    """
    GET {JD_SSO_APP_URL}/api/verifyTicket
      params: ticket, url=request_url, ip=<本机内网 IPv4>, app=JD_SSO_KEY,
              time=<ms timestamp>, sign=md5(token+time+ticket).hexdigest().lower()
    timeout: connect=3s, read=10s
    REQ_FLAG=false → SsoTicketInvalidError
    HTTP ≥4xx / httpx.RequestError → SsoServiceError
    """
```

- **签名字节级一致**:与 configcenter `auth.service.ts:34-40` 对齐(`crypto.createHash('md5').update(token+time+ticket).digest('hex')` = Python `hashlib.md5(s.encode()).hexdigest()`,Node 默认 utf8 小写 hex,确定性同输出)
- **ip 取自本机内网 IPv4**(非请求方 remote_addr):configcenter 用 `getLocalIp()`;本实现同样实现一个 `_get_local_ip()`(socket 法,单测可注入 fake),语义与 `utils.ts getLocalIp` 对齐
- **URL 拼接尾斜杠 normalize**:`JD_SSO_APP_URL` 可能有/无尾 `/`(部署表三态混——`https://ssa.jdtest.net/` 有、`http://ssa.jd.local` 无);`verify_ticket` 内部拼 `{APP_URL.rstrip('/')}/api/verifyTicket` 避免 `//api/...` 拼坏请求。配置侧 §9 部署表已给出混形态,代码侧必须归一
- **不落任何明文 ticket/token/REQ_DATA 日志**;异常包装后上抛,日志由 service 层带出(且不带明文物料)
  - 若调试期需要打印 REQ_DATA 用户身份,按 PRD §6 脱敏格式落到 DEBUG 级:仅 `username[:3] + "***"`,fullname/email/personId 均不落盘,避免实现侧"TRD 禁一切"与"PRD 可脱敏 DEBUG"两种口径漂移

### 3.3 `controllers/console/auth/sso.py` — Thin Adapter(PRD FR-3 落地)

#### `GET /console/api/sso/login`(302 到 ssa 登录页)

```python
if not dify_config.JD_SSO_ENABLED:
    return {"error": "SSO login is not enabled"}, 400
invite_token = request.args.get("invite_token") or None
timezone = _validated_timezone(request.args.get("timezone"))
language = _validated_language(request.args.get("language"))
state = encode_oauth_state(invite_token=invite_token, timezone=timezone, language=language)  # libs/oauth.py:72
callback_url = dify_config.CONSOLE_API_URL + "/console/api/sso/callback" + (f"?state={state}" if state else "")
return redirect(f"{dify_config.JD_SSO_LOGIN_URL}?ReturnUrl={urllib.parse.quote(callback_url)}")
```

复用:`encode_oauth_state/decode_oauth_state`(libs/oauth.py:72-103,纯 base64url+json 编解码,provider 无关)。

#### `GET /console/api/sso/callback`(验票→建账号→签会话→302)

```python
if not dify_config.JD_SSO_ENABLED:
    return {"error": "SSO login is not enabled"}, 400
ticket = request.cookies.get(dify_config.JD_SSO_COOKIE_NAME)
if not ticket:
    return redirect(f"{CONSOLE_WEB_URL}/signin?message=SSO 登录失败,请重试")

try:
    sso_user = jd_sso_lib.verify_ticket(ticket, request.url)
except SsoTicketInvalidError:
    logger.warning("JD SSO ticket invalid")  # 不带明文 ticket
    return redirect(f"{CONSOLE_WEB_URL}/signin?message=SSO 登录失败,请重试")
except SsoServiceError:
    logger.warning("JD SSO service unreachable")
    return redirect(f"{CONSOLE_WEB_URL}/signin?message=SSO 登录服务暂不可用,请稍后重试")

oauth_user = jd_sso_service.to_oauth_user_info(sso_user)  # username.lower() / fullname / email
return _complete_sso_login(oauth_user, request)           # = OAuthCallback.get() 同款后半段
```

**差异最小化**(sso 不 fork `OAuthCallback.get()`,而是**调用同一组模块级函数**):

| 差异点 | sso | oauth.py OAuthCallback.get() |
|---|---|---|
| 用户信息源 | 已验证的 `JdSsoUserInfo`(同步) | provider.get_user_info(token)(含 token 交换) |
| state 解析 | 从 callback query 读 `state`(ReturnUrl 透传) | 同 |
| provider 字符串 | `"jd_sso"` | `"github"/"google"` |
| invite 分支 | **复制** oauth.py:212-232 ~20 行(invite email 校验 / `RegisterService.is_valid_invite_token` / `AccountService.link_account_integrate` / 302 invite-settings) | 内联在方法体,非模块级函数,无 import 路径可复用 |

**复用的模块级函数**(oauth.py 已是模块级定义,sso.py 直接 import,**不修改 oauth.py 一行**):`_generate_account`、`_redirect_with_console_session`、`_get_redirect_target`、`_validated_timezone`、`_validated_language`。`_get_account_by_openid_or_email` 若需直接用到也同法 import。

**invite 分支的复制**是"不动 oauth.py 一行"的工整代价——若将来 oauth.py 把 invite 分支提炼为模块级函数,sso.py 可以直接 import 该函数删掉复制(~20 行);本期不打扰 oauth.py。

### 3.4 续期二次验票(决策 1 + PRD FR-9 落地)

#### `services/jd_sso_service.py` — guard

**异常定义**(本模块独占,controller 从 services 层 import):

```python
class SsoRefreshRejectedError(Exception):
    """jd_sso 绑定用户在 refresh 时二次验票被确定拒绝(ticket 缺失/REQ_FLAG=false)。
    网络/ssa 不可达(SsoServiceError)不抛本异常,走 fail-open。"""
```

```python
def is_jd_sso_bound(account_id: str, session: Session) -> bool:
    return session.scalar(
        select(func.count()).select_from(AccountIntegrate).where(
            AccountIntegrate.account_id == account_id, AccountIntegrate.provider == "jd_sso"
        )
    ) > 0

def assert_refresh_ticket_valid(refresh_token: str, request: Request) -> None:
    """
    决策 1 续期 guard。仅在 JD_SSO_ENABLED 且 refresh_token 归属账号是 jd_sso 绑定用户时,
    强制要求 sso cookie 在线验票;失败 → 抛 SsoRefreshRejectedError(controller 转 401)。
    邮箱/OAuth 账号或无绑定 → return(行为与上游逐字节一致)。
    """
```

**account_id 获取方式**:不解析 refresh_token 的 JWT payload(避免独立实现与主链路的不同步),而是给 `AccountService` 新增公共静态方法:

```python
@staticmethod
def get_account_id_by_refresh_token(refresh_token: str) -> str | None:
    key = AccountService._get_refresh_token_key(refresh_token)  # 既有私有方法公共化调用
    value = redis_client.get(key)
    return value.decode("utf-8") if value else None  # redis 返回 bytes;与主链路 account_service.py:663/685 decode 同形态
```

- 把本方法放 `AccountService` 静态方法是**最小加法**(不改既有 `refresh_token` 主链路,只暴露查询)
- account_id 返回 None → guard 直接 return,主流程走既有 `RefreshTokenNotFoundError` → 401(guard 不重复产生错误响应)

**同日附注(实测 2026-11-03)**:ssa ticket 自身 TTL ≈ 16 小时(createTime→expireTime),远大于 dify access TTL 60min——即大多数情况下 sso cookie 在多个 refresh 周期内持续有效,**不需要**定时清理 retry 等额外机制;cookie 被用户清理或满 16h 后自然失效,触发 SSO 过期 401 分支。此为背景事实,不改变 guard 代码路径。

#### `controllers/console/auth/login.py` `RefreshTokenApi.post()` 集成

在 `new_token_pair = AccountService.refresh_token(...)` **之前**插入 guard(必须先验票再颁发/删除旧 token):

```python
try:
    jd_sso_service.assert_refresh_ticket_valid(refresh_token, request)
except SsoRefreshRejectedError as e:
    return SimpleResultMessageResponse(result="fail", message=str(e)).model_dump(mode="json"), 401
new_token_pair = AccountService.refresh_token(refresh_token, session=session)
```

**错误 D-2 收敛**:沿用 `SimpleResultMessageResponse(result="fail", message=...) + 401`——与本函数现有 `Unauthorized/RefreshTokenNotFoundError` 分支完全同构,不引入新的异常类型到 controller 边界。

### 3.5 `SystemFeatureModel` + 开关(PRD FR-4 落地)

- `SystemFeatureModel`: `enable_jd_sso_login: bool = False`(与 `sso_enforced_for_signin` 字段格式对齐)
- `FeatureService.get_system_features()` 中赋值(双保险——开关开但凭证未配时不漏显按钮):

```python
system_features.enable_jd_sso_login = bool(
    dify_config.JD_SSO_ENABLED
    and dify_config.JD_SSO_KEY
    and dify_config.JD_SSO_TOKEN
    and dify_config.JD_SSO_APP_URL
)
```

### 3.6 注册

`api/controllers/console/__init__.py` `from .auth import (...)` 按字母序加 `sso`(与 fastopenapi 自动路由建立流程对齐),无业务逻辑。

### 3.7 数据模型与端点契约

**零新增表**:`account_integrates` 承载绑定 `provider='jd_sso'` + `open_id=username.lower()`,既有 `Account.get_by_openid(provider, open_id)` / `link_account_integrate` 直接使用。

- **唯一性**:sso 一个 username 对应唯一 Account(`unique_provider_open_id` 约束);一个 Account 可绑多 provider(`unique_account_provider` 允许同账号绑 jd_sso + github 等)
- **小写化规范化**:service 层 `to_oauth_user_info` 强制 `username.lower()`,避免 `BJCHYA/bjchya` 成双账号

**端点契约**(全部 302/400 简单响应,不新增 schema):

| Endpoint | Method | Query | Response |
|---|---|---|---|
| `/console/api/sso/login` | GET | `invite_token?` `timezone?` `language?` | 302 → ssa 登录页(ReturnUrl=dify callback+state)/ 400 `{"error":...}` |
| `/console/api/sso/callback` | GET | `state?`(ReturnUrl 透传) | 302 → CONSOLE_WEB_URL(+cookies)/ 302 → /signin?message=... / 400 |
| `/console/api/refresh-token` | POST | (cookie) | 200 / 401(新增 SSO 过期分支,message 见 D-3) |

**错误协议**:沿用现有 `{"result":"fail","message":"..."}` + HTTP 401(refresh)与 302+`?message=`(signin banner),**不引入新错误码**。

**接口契约不另开 `05-接口与数据契约/`**:本需求无 JSON schema、无字段型 API——三端点全是 302/400,且全部由 ssa 协议与既有 OAuth 机制派生;另开独立契约文档徒增同步成本而零信息增量。

### 3.8 关键序列

#### 首次 SSO 登录(US-1/US-2)

```
Browser                dify Console                ssa.jd.com           PG/Redis
  │ /signin                │                          │                   │
  │──点「京东 SSO 登录」────▶│ GET /sso/login           │                   │
  │                        │──302 sso/login?ReturnUrl=callback?state=xx──▶│
  │                        │                          │──ERP 登录(首次)───▶│ 用户交互
  │                        │◀──302 callback + set .jd.com cookie(sso.jd.com)│
  │──GET /sso/callback?state▶│ cookie: sso.jd.com      │                   │
  │                        │──GET verifyTicket───────▶│                   │
  │                        │◀──REQ_DATA(username,email,fullname)───────────│
  │                        │ get_account_by_openid / get_account_by_email ─▶│ PG
  │                        │ RegisterService.register / link ─────────────▶│ PG
  │                        │ TenantService.create_owner_tenant ───────────▶│ PG
  │                        │ AccountService.login(签 token + 存 refresh) ─▶│ Redis
  │                        │ set access/refresh/csrf cookies
  │◀──302 CONSOLE_WEB_URL──│
```

**跨域变体(D-8,2026-11-04 E2E 实证修正)**:console 域不在 ssa cookie 作用域时(本地 dify.jd.com 回环 ↔ ssa.jdtest.net,或任何跨 *.jdtest.net / *.jd.com 组合),ssa 无法种 cookie,改为在回跳 ReturnUrl 上追加**一次性 service ticket**(30s TTL,`sso_service_ticket=BJ.xxx`)。它是**不可验**的临时票——直接喂 verifyTicket 一律 `REQ_CODE=3`(ssa 官方码表 TICKET_ERROR)。callback 必须先换后验:

```
callback?state&sso_service_ticket
  → GET ssa /api/getTicket(sso_service_ticket)  → 正式 ticket(REQ_DATA=字符串)
  → GET ssa /api/verifyTicket(正式 ticket)      → REQ_DATA 用户信息
  → 成功响应上 Set-Cookie: jd_sso_exchanged_ticket=正式 ticket(host-only/HttpOnly/Lax)
```

`jd_sso_exchanged_ticket` 是我们自写的续期票证 cookie,**故意不复用官方 `sso.jd.com` 名**:跨域浏览器可能同时持有其它域级的同名遗留票(实测:本地测试时浏览器带生产 .jd.com 票,重名 cookie 服务端取值不确定,guard 误取 → 401)。决策-1 guard 读票顺序 = `jd_sso_exchanged_ticket`(自写,环境一定正确) → `sso.jd.com`(ssa 同域原生);refresh 路径不存在 query ST,不读 query。

#### 续期二次验票(US-7)

```
Browser                dify Console                  ssa.jd.com
  │ POST /refresh-token     │                            │
  │ cookies(refresh+sso)    │                            │
  │                         │ assert_refresh_ticket_valid│
  │                         │  ├ get_account_id_by_refresh_token(Redis)
  │                         │  ├ is_jd_sso_bound?(PG)──否→PASS
  │                         │  └ verify_ticket(cookie)──▶│
  │                         │     ├ success → PASS       │
  │                         │     ├ invalid → 401        │
  │                         │     └ unreachable → WARN+PASS
  │                         │ AccountService.refresh_token(删旧签新)
  │◀──200 + 新 cookies─────│
```

### 3.9 决策记录 D-2~D-7 逐条落地

| ADR | TRD 结论 |
|---|---|
| **D-2**(refresh 错误形态) | 沿用 `SimpleResultMessageResponse(result="fail", message=...)+ 401`,与 `LoginApi` 现有 Unauthorized 分支同构;`SsoRefreshRejectedError` 只在 service 层,controller 边界转成 message,不引入新异常类型到 HTTP 面 |
| **D-3**(文案) | 续期失败 message 统一 `SSO 登录已过期,请重新登录`;callback 失败 `SSO 登录失败,请重试` / `SSO 登录服务暂不可用,请稍后重试`——与 `oauth.py` `redirect("/signin?message=...")` 机制 1:1 |
| **D-4**(state 透传) | 走 ReturnUrl query(`?state=...` base64url);**2026-11-04 实测通过**——agent-forge.jdtest.net hosts 回环 + 本地 80 占位服务器 + ssa.jdtest.net 手动登录 → 回跳 URL 原样含 `?state=ABC123`,query 零截损。下方降级 cookie 方案作为未启用的备份保留 |
| **D-5**(域名) | 本期只 agent-forge.jd.com(PRD §2 已决);本文档部署章节仅覆盖 agent-forge.jd.com 的 env;合并到 h2o 子路径属部署层独立需求 |
| **D-6**(开关扩展字段) | SystemFeature 不加 `sso_login_button_label` 等——i18n 硬编码文案;将来多部署形态多文案时再扩展 |
| **D-7**(缺配行为,2026-11-03 反转) | `JD_SSO_ENABLED=true + KEY/TOKEN/APP_URL 任一缺` → **优雅降级**:服务启动正常;SystemFeature 四元组返 false;sso.py 端点统一 400;启动 WARN log 一条不带明文凭证;不 raise——避免可选登录方式成为部署瘫痪面 |
| **D-8**(跨域票证链,2026-11-04 E2E 收敛) | `sso_service_ticket` 是一次性 ST(30s),必须先 `GET /api/getTicket` 换正式票再 verifyTicket——直接验 ST 一律 `REQ_CODE=3`(TICKET_ERROR);换票成功后自写 host-only cookie `jd_sso_exchanged_ticket`(与官方 `sso.jd.com` 异名,防跨域浏览器同名遗留票取值不确定);refresh guard 读票顺序 = exchanged → 官方;实现见 §3.8 跨域变体 |

**延伸记录**(非 D- 决策,但与实现强相关):

| 项 | 内容 |
|---|---|
| **TRD-补充 A**(SystemFeature 判定式收紧) | 相比 PRD FR-4 原文 `JD_SSO_ENABLED and bool(JD_SSO_KEY)`(只判 KEY),本 TRD §3.5 收紧为四元组 `ENABLED and KEY and TOKEN and APP_URL`——防止"配置名配 KEY 未配 TOKEN/URL"的半成品状态漏显按钮;PRD 保持不变,TRD 视为对 PRD 的细化非矛盾 |
| **TRD-补充 B**(sso ticket 生命周期,2026-11-03 实测) | ticket `createTime→expireTime` ≈ 16h,远大于 dify access TTL 60min——sso cookie 几乎总是比 access token 活得久,**不需要**定时刷新 retry 机制;cookie 被用户清理或满 16h 后自然失效,触发 `SSO 登录已过期` 401 |

**D-4 降级 cookie 方案细表**(**未启用,仅作备份**;2026-11-04 V0.1.4 实测 query 原样保留,主方案立;若后续京东 ssa 行为变更或跨域名形态发电,再启用本表):

| 属性 | 值 | 理由 |
|---|---|---|
| name | `jd_sso_state` | 前缀 `jd_sso_` 避免与 ssa 自家 cookie 冲突 |
| value | state json(`{invite_token?, timezone?, language?}`)base64url 编码 | 与 `encode_oauth_state` 同款格式,无新编码逻辑 |
| Max-Age | 600(10 分钟) | 短过 ssa 登录页人均 2~3min 操作时长;过长反而增加 guess 面 |
| Path | `/console/api/sso/` | 最小 scope,只 sso 端点能读 |
| Domain | **不设**(默认 only-current-host) | state 仅当前 agent-forge 主机用,不需要父域 `*.jd.com` 广播——硬编码父域会撞 SSO cookie 设计契约 |
| HttpOnly | **是** | 内容是公开载体(invite_token 非密),但 HttpOnly 仍优——防前端 JS 误用 |
| Secure | **是**(prod)/ 否(jdtest 如果走 https 也行) | 跟随请求 scheme,与 `libs/token.py` 同形态 |
| SameSite | `Lax` | ssa 302 跳转回来是 GET top-level navigation,Lax 允许(与 OAuth state cookie 同) |

## 配置变更

| 环境 | JD_SSO_ENABLED | JD_SSO_KEY | JD_SSO_TOKEN | JD_SSO_APP_URL | JD_SSO_LOGIN_URL |
|---|---|---|---|---|---|
| 本地开发(jdtest) | true | `test3` | `347c6161e79f4b6a8873202dd5fe7e8f` | `https://ssa.jdtest.net/` | `https://ssa.jdtest.net/sso/login` |
| 预发(beta-ssa) | true | JoyID 预发 appkey | JoyID 预发 token | `https://beta-ssa.jd.com/` | `https://beta-ssa.jd.com/sso/login` |
| 生产 | true | JoyID 生产 appkey | JoyID 生产 token(DUCC 注入) | `http://ssa.jd.local` | `https://ssa.jd.com/sso/login` |

`.env.example` 增量:

```bash
# JD Unified SSO (ssa.jd.com)
# Apply for AppKey/AppToken: https://am.jd.com/page/access/staff/sso → 员工账号 SSO
JD_SSO_ENABLED=false
JD_SSO_KEY=
JD_SSO_TOKEN=
JD_SSO_APP_URL=
# JD_SSO_COOKIE_NAME=sso.jd.com
# JD_SSO_LOGIN_URL=https://ssa.jd.com/sso/login
```

## 验证方式

### 单测(必须)

| 文件 | 关键用例 |
|---|---|
| `api/tests/unit_tests/libs/test_jd_sso.py` | (1) 签名与 Node 版字节一致(固定 token+time+ticket 对照值);(2) REQ_FLAG=false → SsoTicketInvalidError;(3) 网络异常 → SsoServiceError;(4) timeout 生效 |
| `api/tests/unit_tests/controllers/console/auth/test_sso.py` | (1) JD_SSO_ENABLED=false → 400;(2) callback 无 cookie → 302 + message;(3) 新账号注册路径;(4) email 匹配绑定路径;(5) register 开关关 → 302 register denied message;(6) invite_token 透传到 _generate_account |
| `api/tests/unit_tests/services/test_jd_sso_service.py` | (1) 绑定+有效 ticket→PASS;(2) 绑定+无效→SsoRefreshRejectedError;(3) 绑定+网络异常→PASS(降级)+WARN log;(4) 无绑定→直接 PASS |

### 集成/手测(PRD AC-13/AC-14)

- 公用凭据(test3)+ jdtest 域 + 手工登录 ssa.jdtest.net 浏览器 cookie 真实验证 callback 与 refresh 两分支
- JD_SSO_ENABLED=false 时执行邮箱+GitHub E2E 回归——必须与上游逐字节一致

### 实现 PR 前的 D-4 实测清单

- [x] 真实浏览器走一次 ssa.jdtest.net → ReturnUrl callback?state=xxx,检查 state 是否保留(**2026-11-04 PASS**:回跳 URL 原样含 `?state=ABC123`,query 零截损)
- [x] callback 中能读取到 cookie `sso.jd.com`(2026-11-03 curl + DevTools 已实证)
- [x] verify_ticket 真实返回 REQ_DATA 字段集(username/email/fullname)完整(2026-11-03 实证,ticket `BJ.*`,REQ_DATA 完整字段集)

## 风险与缓解

| 风险 | 影响 | 缓解 |
|---|---|---|
| JoyID 审批时效不可控阻塞生产上线 | 无法开 JD_SSO_ENABLED=true 走生产 | 开发/测试用公用凭据并行;审批未完时生产保持 `false`,走邮箱登录兜底;审批通过仅改 env 立即开 |
| ssa 回跳 query 是否保留 | invite 流程断链 | §5 D-4 实测清单前置;失败降级 cookie 方案,代码改动 < 20 行 |
| AppToken 泄漏 → 可伪造任意用户身份 | 高 | 凭证走部署平台托管;.env.example 只放键名;源码/migration 不含凭证;泄漏可即时轮换 |
| ssa.jd.local 在生产不可达 | 登录面挂起 | 生产域用 ssoAppUrl `http://ssa.jd.local`(内网直连);预发/测试用公网域名;健康检查待运维需求另提 |
| token 只在 callback + refresh 两次验证,sso cookie 被清理后长效 token 仍可用 | 下线延迟 ≤ access TTL 60min | 与官方 SDK cacheTime=1800s 同量级;决策 1 已评审并记录对齐理由 |
| 大写 ERP username 造成双账号 | 身份分裂 | service 层强制 `.lower()`,签名一致后由 openid 唯一性保证收敛;单测覆盖 |
| **ERP username 转部门/离职后复用(PR 等级中,原 PRD §10 未覆盖)** | 老用户 ERP 被新公司分给他人 → 新人在本系统继承老账号数据 | **接受风险**:账号与系统数据所有权归 ERP 当下所有人;与京东其他内部应用 policy 一致(ERP 是身份锚);同时保留 email 匹配兜底(用户 ERP 变更但 jd.com email 未变场景) |
| **email 合并触发的身份冒用(PR 等级中,原 PRD §10 未接)** | 攻击者先以 `victim@jd.com` 注册邮箱账号,再诱导 victim 做 sso 绑定 | **接受风险**:sso 登录本身已证明 ERP 身份,绑定的受害者视角是合法操作;风险源头是"上游邮箱注册流程不验证 `@jd.com` 邮箱所有权"——属上游 login.py 邮箱验证码链路责任,本 PRD 不重复加固(见 PRD §10) |

## 迁移与回滚

**零数据迁移**:不建新表,不动 `account_integrates` 结构。

**回滚策略**:`JD_SSO_ENABLED=false` 即**及时回退**——后端端点 400、前端不出现按钮、既有邮箱/OAuth 登录原样继续。已绑定的 `account_integrates` 用户仍可用邮箱密码登录(password 字段不动);无密码的纯 SSO 账号在开关关闭后彻底失去登录途径,需管理员手工重置密码——结论:**本需求任何阶段都不建议下线邮箱密码登录**,始终保留至少一个非 sso 途径给管理员。

## 相关决策

- [决策 1: ssa 验票频率 — callback 一次 + refresh 续期第二次,不做每请求验票](../10-决策记录/console-jd-sso-login-decisions.md#决策-1-ssa-验票频率--callback-一次--refresh-续期第二次不做每请求验票)
- D-2~D-6 已收敛入 §3.9,决策记录文档中对应条目状态应同步更新为"已收敛"
