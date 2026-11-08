import enum
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from werkzeug.exceptions import Unauthorized

from configs import dify_config
from libs.helper import TokenManager
from libs.passport import PassportService
from libs.password import compare_password
from models import Account, AccountStatus, TenantAccountJoin, WebAppAccessControl
from models.model import App, Site
from services.account_service import AccountService
from services.app_service import AppService
from services.errors.account import AccountLoginError, AccountNotFoundError, AccountPasswordError
from services.jd_sso_service import is_jd_sso_bound
from tasks.mail_email_code_login import send_email_code_login_mail_task


class WebAppAccessMode(enum.StrEnum):
    """访问模式(本地化,决策 3):原定义在 enterprise_service,随企业插件移除迁回本地。"""

    PUBLIC = "public"
    PRIVATE = "private"
    PRIVATE_ALL = "private_all"
    SSO_VERIFIED = "sso_verified"


PERMISSION_CHECK_MODES: frozenset[WebAppAccessMode] = frozenset(
    {WebAppAccessMode.PRIVATE, WebAppAccessMode.PRIVATE_ALL}
)


class WebAppAuthType(enum.StrEnum):
    """Enum for web app authentication types."""

    PUBLIC = "public"
    INTERNAL = "internal"
    EXTERNAL = "external"


class WebAppAuthService:
    """Service for web app authentication."""

    @staticmethod
    def authenticate(email: str, password: str, session: Session) -> Account:
        """authenticate account with email and password"""
        account = AccountService.get_account_by_email_with_case_fallback(email, session=session)
        if not account:
            raise AccountNotFoundError()

        if account.status == AccountStatus.BANNED:
            raise AccountLoginError("Account is banned.")

        if account.password is None or not compare_password(password, account.password, account.password_salt):
            raise AccountPasswordError("Invalid email or password.")

        return account

    @classmethod
    def login(cls, account: Account) -> str:
        access_token = cls._get_account_jwt_token(account=account, auth_type="internal")

        return access_token

    @classmethod
    def login_external(cls, account: Account) -> str:
        """签发 SSO(external)登录令牌 — 老 Dify 无此方法(企业 SSO 在企业插件内),本地自研。"""
        return cls._get_account_jwt_token(account=account, auth_type="external")

    @classmethod
    def get_user_through_email(cls, email: str, session: Session):
        account = AccountService.get_account_by_email_with_case_fallback(email, session=session)
        if not account:
            return None

        if account.status == AccountStatus.BANNED:
            raise Unauthorized("Account is banned.")

        return account

    @classmethod
    def send_email_code_login_email(
        cls, account: Account | None = None, email: str | None = None, language: str = "en-US"
    ):
        email = account.email if account else email
        if email is None:
            raise ValueError("Email must be provided.")

        code = "".join([str(secrets.randbelow(exclusive_upper_bound=10)) for _ in range(6)])
        token = TokenManager.generate_token(
            account=account, email=email, token_type="email_code_login", additional_data={"code": code}
        )
        send_email_code_login_mail_task.delay(
            language=language,
            to=account.email if account else email,
            code=code,
        )

        return token

    @classmethod
    def get_email_code_login_data(cls, token: str) -> dict[str, Any] | None:
        return TokenManager.get_token_data(token, "email_code_login")

    @classmethod
    def revoke_email_code_login_token(cls, token: str):
        TokenManager.revoke_token(token, "email_code_login")

    @classmethod
    def _get_account_jwt_token(cls, account: Account, auth_type: str) -> str:
        exp_dt = datetime.now(UTC) + timedelta(minutes=dify_config.ACCESS_TOKEN_EXPIRE_MINUTES)
        exp = int(exp_dt.timestamp())

        payload = {
            "sub": "Web API Passport",
            "user_id": account.id,
            "session_id": account.email,
            "token_source": "webapp_login_token",
            "auth_type": auth_type,
            "exp": exp,
        }

        token: str = PassportService().issue(payload)
        return token

    @classmethod
    def get_app_access_mode_by_id(cls, app_id: str, *, session: Session) -> str:
        """读取站点访问模式(本地化:原为企业插件 /webapp/access-mode)。"""
        site = session.scalar(select(Site).where(Site.app_id == app_id))
        return site.access_mode if site else WebAppAccessMode.PUBLIC

    @classmethod
    def is_app_require_permission_check(
        cls, app_code: str | None = None, app_id: str | None = None, access_mode: str | None = None, *, session: Session
    ) -> bool:
        """
        Check if the app requires permission check based on its access mode.
        """
        if access_mode:
            return access_mode in PERMISSION_CHECK_MODES

        if not app_code and not app_id:
            raise ValueError("Either app_code or app_id must be provided.")

        if app_code:
            app_id = AppService.get_app_id_by_code(app_code, session=session)
        if not app_id:
            raise ValueError("App ID could not be determined from the provided app_code.")

        mode = cls.get_app_access_mode_by_id(app_id, session=session)
        return mode in PERMISSION_CHECK_MODES

    @classmethod
    def get_app_auth_type(
        cls, app_code: str | None = None, access_mode: str | None = None, *, session: Session
    ) -> WebAppAuthType:
        """
        Get the authentication type for the app based on its access mode.
        """
        if not app_code and not access_mode:
            raise ValueError("Either app_code or access_mode must be provided.")

        if access_mode:
            if access_mode == WebAppAccessMode.PUBLIC:
                return WebAppAuthType.PUBLIC
            elif access_mode in PERMISSION_CHECK_MODES:
                return WebAppAuthType.INTERNAL
            elif access_mode == WebAppAccessMode.SSO_VERIFIED:
                return WebAppAuthType.EXTERNAL

        if app_code:
            app_id = AppService.get_app_id_by_code(app_code, session=session)
            mode = cls.get_app_access_mode_by_id(app_id, session=session)
            return cls.get_app_auth_type(access_mode=mode, session=session)

        raise ValueError("Could not determine app authentication type.")

    @classmethod
    def is_user_allowed_to_access_webapp(
        cls, account_id: str, app_id: str, access_mode: str, *, session: Session
    ) -> bool:
        """权限判定(本地化,决策 4):替换企业插件 /webapp/permission。

        - private → account 在指定成员白名单
        - private_all → account 属于 app 所在租户成员
        - sso_verified → account 绑定 jd_sso(SSO 验证)
        - public → 放行(调用方不应走到这里)
        """
        if access_mode == WebAppAccessMode.PRIVATE:
            return (
                session.scalar(
                    select(func.count())
                    .select_from(WebAppAccessControl)
                    .where(
                        WebAppAccessControl.app_id == app_id,
                        WebAppAccessControl.account_id == account_id,
                    )
                )
                or 0
            ) > 0

        if access_mode == WebAppAccessMode.PRIVATE_ALL:
            app_model = session.scalar(select(App).where(App.id == app_id))
            if not app_model:
                return False
            return (
                session.scalar(
                    select(func.count())
                    .select_from(TenantAccountJoin)
                    .where(
                        TenantAccountJoin.tenant_id == app_model.tenant_id,
                        TenantAccountJoin.account_id == account_id,
                    )
                )
                or 0
            ) > 0

        if access_mode == WebAppAccessMode.SSO_VERIFIED:
            return is_jd_sso_bound(account_id, session=session)

        return True
