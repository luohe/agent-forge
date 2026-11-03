"""JD Unified SSO service — identity translation + renewal guard.

Sits above :mod:`libs.jd_sso` (protocol gateway). Owns the JD SSO specific
business rules that don't belong to the Gateway:

- Translating ssa ``JdSsoUserInfo`` into the OAuth-compatible ``OAuthUserInfo``
  consumed by the shared ``_generate_account`` pipeline (openid is always
  lowercased — ERP pins may arrive in mixed case).
- Detecting whether an account is bound to provider ``jd_sso``.
- The 决策-1 refresh-token re-verification guard
  (:func:`assert_refresh_ticket_valid`). The guard calls verifyTicket at most
  once per access_token rotation and only for bound accounts.

Contract: docs/action/需求开发/03-TRD/console-jd-sso-login-backend.md §3.4.
"""

import logging

from flask import Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from configs import dify_config
from libs.jd_sso import (
    JdSsoUserInfo,
    SsoServiceError,
    SsoTicketInvalidError,
    verify_ticket,
)
from libs.oauth import OAuthUserInfo
from models.account import AccountIntegrate
from services.account_service import AccountService

logger = logging.getLogger(__name__)

# Provider tag persisted in AccountIntegrate. Keeps parity with GitHub/Google
# "github"|"google" so the same account can hold multiple provider bindings.
JD_SSO_PROVIDER = "jd_sso"

# Cookie carrying the FORMAL ticket minted by our own callback after the
# getTicket swap (cross-domain path). It must NOT reuse the official
# `sso.jd.com` name: an off-scope browser may already hold a same-named cookie
# from another domain scope (e.g. a production .jd.com ticket while testing
# against ssa.jdtest.net), and duplicate cookie names make the inbound value
# nondeterministic — the refresh guard could replay a ticket for the WRONG ssa
# environment and spuriously 401. Same-domain path never sets this cookie; the
# guard falls back to the official `sso.jd.com` cookie planted by ssa itself.
JD_SSO_EXCHANGED_COOKIE_NAME = "jd_sso_exchanged_ticket"


class SsoRefreshRejectedError(Exception):
    """Refresh path: jd_sso bound account whose sso ticket is missing/invalid.

    Service-only exception — the controller translates it to the user-facing
    ``SimpleResultMessageResponse(result="fail", message=...)`` + 401 pair
    (decision D-2). The exception message itself is shown to end users, so it
    must contain only the localized, safe-to-display text.
    """

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def to_oauth_user_info(sso_user: JdSsoUserInfo) -> OAuthUserInfo:
    """Translate ssa identity into the OAuthUserInfo ``_generate_account`` accepts.

    Openid (``OAuthUserInfo.id``) is always lowercased: ssa returns ERP pins in
    mixed case (``BJCHYA`` vs ``bjchya``) and we must not split identity across
    case variants — the shared unique constraint is on ``(provider, open_id)``.
    """
    return OAuthUserInfo(
        id=sso_user.username.lower(),
        name=sso_user.fullname,
        email=sso_user.email,
    )


def is_jd_sso_bound(account_id: str, *, session: Session) -> bool:
    """Return True iff the account has an ``AccountIntegrate(provider="jd_sso")`` row."""
    count = session.scalar(
        select(func.count())
        .select_from(AccountIntegrate)
        .where(AccountIntegrate.account_id == account_id, AccountIntegrate.provider == JD_SSO_PROVIDER)
    )
    return bool(count)


def assert_refresh_ticket_valid(refresh_token: str, request: Request, *, session: Session) -> None:
    """决策-1 续期二次验票:绑定 jd_sso 的账号在 refresh 时再打一次 ssa。

    Branches (AND-gated early-exit, each Cheap before Expensive):

    1. ``JD_SSO_ENABLED=false`` → PASS. Same byte-level behavior as the upstream
       refresh path (AC-5 regression).
    2. ``refresh_token`` does not resolve to an account → PASS. The downstream
       :meth:`AccountService.refresh_token` raises ``RefreshTokenNotFoundError``
       and produces a canonical 401 — don't pre-empt it here.
    3. Account not bound to ``jd_sso`` → PASS. Email/OAuth accounts must see
       zero behavioral change (AC-14).
    4. Bound + ``sso.jd.com`` cookie present and ``verifyTicket`` succeeds → PASS.
    5. Bound + cookie missing or ``SsoTicketInvalidError`` → raise
       :class:`SsoRefreshRejectedError` with the user-facing message (D-3).
    6. Bound + ssa network/HTTP failure → PASS + WARN (fail-open, mirroring
       official SSO SDK ``enableDegrade=true`` semantics — a ssa outage must
       not kick the whole site out).
    """
    if not dify_config.JD_SSO_ENABLED:
        return

    account_id = AccountService.get_account_id_by_refresh_token(refresh_token)
    if not account_id:
        return

    if not is_jd_sso_bound(account_id, session=session):
        return

    # The refresh path reads only cookies, in precedence order:
    # 1. ``jd_sso_exchanged_ticket`` — the formal ticket our own callback minted
    #    via the getTicket swap (cross-domain path). Most precise: guaranteed to
    #    belong to the configured JD_SSO_APP_URL environment.
    # 2. Official ``sso.jd.com`` cookie — planted by ssa itself in same-domain
    #    deployments; may be absent or belong to a DIFFERENT ssa environment
    #    when running cross-domain (see the constant's comment).
    # A `sso_service_ticket` query param never appears here — it's a 30s
    # one-shot artifact of the login callback and verifyTicket rejects it
    # as-is (REQ_CODE=3).
    ticket = request.cookies.get(JD_SSO_EXCHANGED_COOKIE_NAME) or request.cookies.get(
        dify_config.JD_SSO_COOKIE_NAME
    )
    if not ticket:
        raise SsoRefreshRejectedError("SSO 登录已过期,请重新登录")

    try:
        verify_ticket(
            ticket,
            request.url,
            app_key=dify_config.JD_SSO_KEY,
            app_token=dify_config.JD_SSO_TOKEN,
            app_url=dify_config.JD_SSO_APP_URL,
        )
    except SsoTicketInvalidError as e:
        raise SsoRefreshRejectedError("SSO 登录已过期,请重新登录") from e
    except SsoServiceError:
        # fail-open (官方 SDK enableDegrade 语义):ssa 大面积抖动不应踢出整
        # 站用户。Log中含 account_id 与 ssa 异常类型,不含 ticket / token 明文。
        logger.warning(
            "JD SSO verifyTicket unreachable during refresh for account_id=%s; fail-open allowed",
            account_id,
        )
