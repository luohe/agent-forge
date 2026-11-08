# webapp-access-auth — 后端 TRD

> 状态: 已完成 | 日期: 2026-11-08

## 关联文档

- PRD: [webapp-access-auth](../02-PRD/webapp-access-auth.md)
- 决策: [webapp-access-auth-decisions](../10-决策记录/webapp-access-auth-decisions.md)
- 前端 TRD: [webapp-access-auth-frontend](webapp-access-auth-frontend.md)

---

## 1. 目标

恢复老 Dify webapp 访问鉴权后端,并本地化权限层(无企业插件),接入京东 ssa SSO。

核心原则(用户定):**能恢复的删代码尽量恢复,老 Dify 没有的(本地 access_mode/白名单 + JD ssa webapp SSO)才自研。**

## 2. 数据模型

### 2.1 `sites` 表加一列

```python
# api/models/model.py — Site
access_mode: Mapped[str] = mapped_column(String(16), nullable=False, server_default=sa.text("'public'"))
```

枚举 `public/private/private_all/sso_verified`(见 `WebAppAccessMode`,决策 3)。
> 决策 8 收敛:登录入口唯一(京东 SSO),`enable_sso` 无有效自由度,概念整体删除;
> SSO 可用性由 `access_mode != public` 直接判定。

### 2.2 新表 `webapp_access_controls`(指定成员白名单)

```python
class WebAppAccessControl(Base):
    __tablename__ = "webapp_access_controls"
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name="webapp_access_control_pkey"),
        sa.UniqueConstraint("app_id", "account_id", name="webapp_access_control_app_account_uniq"),
        sa.Index("webapp_access_control_app_id_idx", "app_id"),
    )
    id: Mapped[str] = mapped_column(StringUUID, default=lambda: str(uuid4()))
    app_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    account_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    created_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    created_at: Mapped[datetime] = mapped_column(sa.DateTime, nullable=False, server_default=func.current_timestamp())
```

### 2.3 Alembic 迁移

新增 `api/migrations/versions/<hash>_add_webapp_access_auth.py`:两列 + 新表。

## 3. 恢复与本地化清单

### 3.1 常量

- `api/constants/__init__.py` 恢复 `COOKIE_NAME_WEBAPP_ACCESS_TOKEN = "webapp_access_token"`(被删)。

### 3.2 `libs/token.py`(恢复两个函数,原样)

```python
def extract_webapp_access_token(request: Request) -> str | None:
    return request.cookies.get(_real_cookie_name(COOKIE_NAME_WEBAPP_ACCESS_TOKEN)) or _try_extract_from_header(request)

def clear_webapp_access_token_from_cookie(response: Response, samesite: str = "Lax"):
    _clear_cookie(response, COOKIE_NAME_WEBAPP_ACCESS_TOKEN, samesite)
```

### 3.3 枚举与访问模式(本地化)

恢复 `WebAppAccessMode`、`PERMISSION_CHECK_MODES`、`WebAppAuthType`(原在 `enterprise_service.py`,本地化后落位见 3.4)。

### 3.4 `services/webapp_auth_service.py`(恢复 + 本地化)

从 `c578bb32^` 恢复原文,做以下**本地化**改动:

1. `is_app_require_permission_check` / `get_app_auth_type` 由"读 `EnterpriseService.WebAppAuth.get_app_access_mode_by_id`"改为"读 `Site.access_mode`":
   ```python
   @staticmethod
   def get_app_access_mode_by_id(app_id, *, session) -> str:
       site = session.scalar(select(Site).where(Site.app_id == app_id))
       return site.access_mode if site else WebAppAccessMode.PUBLIC
   ```
2. 移除 `services.enterprise.enterprise_service` 的 `WebAppAccessMode/PERMISSION_CHECK_MODES` 依赖;`WebAppAccessMode`、`PERMISSION_CHECK_MODES` 定义在本服务内(或独立 `webapp_access_mode.py`)。
3. 新增 SSO(external)登录令牌签发(老 Dify 无此方法,自研):
   ```python
   @classmethod
   def login_external(cls, account: Account) -> str:
       # 与 login 相同 payload, auth_type="external"
   ```
4. 新增权限判定(替换 `EnterpriseService.WebAppAuth.is_user_allowed_to_access_webapp`):
   ```python
   @classmethod
   def is_user_allowed_to_access_webapp(cls, account_id, app_id, access_mode, *, session) -> bool:
       if access_mode == WebAppAccessMode.PRIVATE:
           return exists(webapp_access_controls(app_id, account_id))
       if access_mode == WebAppAccessMode.PRIVATE_ALL:
           return account 属于 app 所在租户成员
       if access_mode == WebAppAccessMode.SSO_VERIFIED:
           return is_jd_sso_bound(account_id)
       return True
   ```
5. 其余(`authenticate`/`login`/`get_user_through_email`/`send_email_code_login_email`/`get_email_code_login_data`/`revoke_email_code_login_token`/`_get_account_jwt_token`)原文恢复。

### 3.5 `controllers/web/login.py`(恢复 + 去企业门控)

从 `c578bb32^` 恢复原文,改动:

- 删除 `@only_edition_enterprise` 装饰器(本地化,不再有企业 license 门控)。
- `LoginStatusApi` 中 `is_public` 判定由 `not dify_config.ENTERPRISE_ENABLED or not WebAppAuthService.is_app_require_permission_check(...)` 改为 `access_mode == public`(本地读)。
- 其余(`LoginApi`/`LogoutApi`/`EmailCodeLoginSendEmailApi`/`EmailCodeLoginApi`/`_log_web_login_failure`)原文恢复。

### 3.6 `controllers/web/forgot_password.py`(恢复 + 去企业门控)

从 `c578bb32^` 恢复原文,仅删除 `@only_edition_enterprise`。

### 3.7 `controllers/web/sso.py`(自研,JD ssa webapp SSO)

参照 `controllers/console/auth/sso.py`,做 webapp 变体:

- `GET /api/sso/login` — 302 到 `JD_SSO_LOGIN_URL?ReturnUrl=<webapp callback>`,state 透传 `redirect_url`(回跳 agent 页)。
- `GET /api/sso/callback` — 验票 → `to_oauth_user_info` → `_generate_account(JD_SSO_PROVIDER, oauth_user)` → 得 Account → `WebAppAuthService.login_external(account)` 签发 webapp access token → set cookie → 302 回 `redirect_url`。
- `_sso_is_usable` 判定 JD 四元组(平台级 ssa 配置齐全)。
- `SsoLogin.get` 站点门禁:site 存在且 `access_mode != public`(public 匿名可达,SSO 登录对其无意义)。
- 站点门禁/平台不可用/验票失败等一律 302 回登录页附 message,不回裸 JSON(CR 修复后记)。
- 建号/建工作区/占席位错误处理与 console 对齐(redirect 到 webapp-signin 带 message)。

### 3.8 `controllers/web/passport.py`(恢复登录分支)

在现有匿名分支前插入 `c578bb32^` 的鉴权分支,本地化:

```python
app_auth_type = WebAppAuthService.get_app_auth_type(app_code=app_code, session=db.session())
if app_auth_type != WebAppAuthType.PUBLIC:
    enterprise_user_decoded = decode_enterprise_webapp_user_id(extract_webapp_access_token(request))
    if not enterprise_user_decoded:
        raise WebAppAuthRequiredError()
    return dump_response(PassportAccessTokenResponse,
        exchange_token_for_existing_web_user(app_code, enterprise_user_decoded, app_auth_type))
```

`decode_enterprise_webapp_user_id` / `exchange_token_for_existing_web_user` / `_exchange_for_public_app_token` 从 `c578bb32^` 原样恢复(仅去掉 `system_features.webapp_auth.enabled` 总门控)。

### 3.9 `controllers/web/wraps.py`(恢复访问闸门)

恢复 `_validate_webapp_token` / `_validate_user_accessibility`,本地化:

- 去掉 `FeatureService.webapp_auth.enabled` 总门控,直接读 `site.access_mode`:
  ```python
  access_mode = site.access_mode
  app_web_auth_enabled = access_mode != WebAppAccessMode.PUBLIC
  ```
- `_validate_user_accessibility` 中权限判定改调本地 `WebAppAuthService.is_user_allowed_to_access_webapp`。
- 保留 `token_source=="webapp"` 校验与 `WebAppAuthRequiredError`/`WebAppAuthAccessDeniedError`。

### 3.10 `controllers/web/error.py`(恢复两个异常)

恢复 `WebAppAuthRequiredError`(code 401)、`WebAppAuthAccessDeniedError`(code 403)。

### 3.11 `controllers/web/__init__.py`(注册路由)

`from . import` 增加 `login, forgot_password, sso`;`__all__` 同步。

### 3.12 console 站点读写(`controllers/console/app/site.py`)

- `AppSiteUpdatePayload` 增加 `access_mode: str | None`。
- `AppSiteResponse` 增加 `access_mode: str`。
- `post` 的 attr 列表增加 `access_mode`。

### 3.13 成员白名单 API(console,自研)

新增 `controllers/console/app/webapp_member.py`(或并入 site.py):

- `GET /console/api/apps/<app_id>/webapp-members` — 列白名单。
- `POST /console/api/apps/<app_id>/webapp-members` — 批量增删(account_id 列表)。
- 均走 console RBAC(`APP_RELEASE_AND_VERSION`)与多租户边界。

## 4. 认证与错误协议

- 登录令牌:`PassportService.issue`,`token_source=webapp_login_token`,`auth_type=internal|external`,`user_id=account.id`,`session_id=account.email`。
- 交换令牌:`token_source=webapp`,含 `user_id/end_user_id/auth_type/granted_at/exp`。
- 错误:`WebAppAuthRequiredError`(401,前端据此跳登录)、`WebAppAuthAccessDeniedError`(403)。
- 多租户:所有 `Site/App/Account/webapp_access_controls` 查询按 `app_id` → `tenant_id` 归属链路限定。

## 5. 非功能

- 无新外部依赖;JD ssa 走既有 `libs/jd_sso.py` Gateway,SSO 故障降级策略与 console 一致。
- 迁移幂等,默认值保证存量 Agent 行为不变。

## 6. 验证

- 后端 type/lint:`dev/pyrefly-check-local api/...`、`dev/reformat`。
- 恢复的单测:`test_webapp_auth_service.py`、`test_web_login.py`、`test_web_forgot_password.py`、`test_passport.py`(按需适配本地化断言)。

## CR 修复后记(2026-11-08)

子代理 CR 后的收口变更,与上文正文不一致处以本节为准:

- `exchange_token_for_existing_web_user`:INTERNAL 模式不再要求登录令牌 `auth_type == "internal"`(平台只开放 JD SSO,令牌恒为 external);真正的门禁是发 passport 前的白名单/全员预检,拒绝抛 `WebAppAuthAccessDeniedError`。
- `WebAppAuthAccessDeniedError.code` 401 → **403**:401 会被前端当「会话过期」清登录态重登,构成登出-重登-再拒绝循环;403 + `web_app_access_denied` 才是死态信号。
- `end_user_id`、`session_id` 查找改为 `if/elif`;删除不可达的 `WebAppAuthType.PUBLIC` case 与 `_exchange_for_public_app_token`。
- `/sso/login`、`/sso/callback` 的所有失败分支不再回裸 JSON 400(整页跳转白屏),统一 302 回 `{APP_WEB_URL}/webapp-signin?message=<quoted>`,由登录页 `AppUnavailable` 承接。
- `decode_jwt_token` 请求头缺失时改用 `or ""`,不再产生 `"None"` 哨兵字符串。
- 已知不修复(老 Dify 对齐,记录在案):403 passport 请求失败后下一次请求依赖换 token 重建;临时 token 刷新窗口期并发请求可能短暂失败。
