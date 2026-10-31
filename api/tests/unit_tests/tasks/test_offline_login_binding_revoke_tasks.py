"""``cascade_revoke_offline_login_bindings`` 单测(ADR 决策 6,M1 门禁)。

不变量:
1. WHERE 只含 ``account_id + status=ACTIVE`` 与 scope 无关 — 同一 account 的
   trigger + service_api 两种 scope 的 active 行必须**同时**被级联 revoked。
2. 其他 account 的行不受影响(tenant/account 边界)。
3. 已 revoked 的行不再翻转(幂等)。

由 trigger-login-binding 阶段"零新逻辑"承诺背书:泛化后本 task 不换一句 SQL。
"""

from __future__ import annotations

import time
from uuid import uuid4

import pytest
from sqlalchemy import select

from models.account import Account, AccountStatus
from models.model import App
from models.offline_login_binding import (
    CaptureSource,
    OfflineLoginBinding,
    OfflineLoginBindingScope,
    OfflineLoginBindingStatus,
    RevokedReason,
    UserExpiresPolicy,
)
from tasks.offline_login_binding_revoke_tasks import cascade_revoke_offline_login_bindings

_TEST_SECRET = "offline-login-revoke-task-secret"


@pytest.fixture(autouse=True)
def _provide_secret_key() -> None:
    from configs import dify_config

    original = dify_config.SECRET_KEY
    dify_config.SECRET_KEY = _TEST_SECRET
    try:
        yield
    finally:
        dify_config.SECRET_KEY = original


def _new_account() -> Account:
    return Account(
        email=f"{uuid4().hex[:8]}@example.com",
        name=f"acc-{uuid4().hex[:6]}",
        status=AccountStatus.ACTIVE,
        password="hashed",
        password_salt="salt",
    )


def _new_app(tenant_id: str) -> App:
    return App(
        tenant_id=tenant_id,
        name=f"app-{uuid4().hex[:6]}",
        mode="agent-chat",
        icon="",
        enable_site=False,
        enable_api=False,
        max_active_requests=None,
    )


def _make_binding(
    *,
    tenant_id: str,
    app_id: str,
    scope_type: OfflineLoginBindingScope,
    scope_id: str,
    account_id: str,
    status: OfflineLoginBindingStatus = OfflineLoginBindingStatus.ACTIVE,
) -> OfflineLoginBinding:
    now = int(time.time())
    return OfflineLoginBinding(
        tenant_id=tenant_id,
        app_id=app_id,
        scope_type=scope_type,
        scope_id=scope_id,
        account_id=account_id,
        registered_domain=f"{uuid4().hex[:6]}.com",
        capture_source=CaptureSource.FORWARD,
        wrapped_capture="dGhlLWZha2Utd3JhcHBlZA==",  # task 不碰密文,占位即可
        item_expires_at=now + 3600,
        effective_expires_at=now + 3600,
        user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
        custom_days=None,
        status=status,
        revoked_reason=None,
    )


class TestCascadeRevokeAcrossScopes:
    def test_trigger_and_service_api_rows_both_revoked(self, sqlite_session):
        """同一 account 下 trigger + service_api 行同时级联 revoked(决策 6 扩域验证)。"""
        tenant_id = str(uuid4())
        victim = _new_account()
        bystander = _new_account()
        app = _new_app(tenant_id)
        sqlite_session.add_all([victim, bystander, app])
        sqlite_session.flush()

        rows = [
            _make_binding(
                tenant_id=tenant_id,
                app_id=app.id,
                scope_type=OfflineLoginBindingScope.TRIGGER,
                scope_id=str(uuid4()),
                account_id=victim.id,
            ),
            _make_binding(
                tenant_id=tenant_id,
                app_id=app.id,
                scope_type=OfflineLoginBindingScope.SERVICE_API,
                scope_id=app.id,
                account_id=victim.id,
            ),
            # 已 revoked 行:幂等,不再动
            _make_binding(
                tenant_id=tenant_id,
                app_id=app.id,
                scope_type=OfflineLoginBindingScope.TRIGGER,
                scope_id=str(uuid4()),
                account_id=victim.id,
                status=OfflineLoginBindingStatus.REVOKED,
            ),
            # 其他 account 的同名 scope:不得被波及
            _make_binding(
                tenant_id=tenant_id,
                app_id=app.id,
                scope_type=OfflineLoginBindingScope.TRIGGER,
                scope_id=str(uuid4()),
                account_id=bystander.id,
            ),
        ]
        sqlite_session.add_all(rows)
        sqlite_session.commit()
        victim_trigger, victim_service_api, already_revoked, other_account_row = rows

        result = cascade_revoke_offline_login_bindings(str(victim.id))

        assert result == {"revoked": 2, "skipped": 0, "account_id": str(victim.id)}

        sqlite_session.expire_all()
        got = {
            r.id: r
            for r in sqlite_session.scalars(
                select(OfflineLoginBinding).where(OfflineLoginBinding.id.in_([r.id for r in rows]))
            ).all()
        }
        assert got[victim_trigger.id].status == OfflineLoginBindingStatus.REVOKED
        assert got[victim_trigger.id].revoked_reason == RevokedReason.LOGOUT
        assert got[victim_trigger.id].revoked_at is not None
        assert got[victim_service_api.id].status == OfflineLoginBindingStatus.REVOKED
        assert got[victim_service_api.id].revoked_reason == RevokedReason.LOGOUT
        # 幂等:已 revoked 行的 reason 保留原值(本 fixture 为 None → LOGOUT 覆盖现状)
        assert got[already_revoked.id].status == OfflineLoginBindingStatus.REVOKED
        # 他人行原样
        assert got[other_account_row.id].status == OfflineLoginBindingStatus.ACTIVE
        assert got[other_account_row.id].revoked_at is None

    def test_invalid_payload_returns_zero(self):
        """payload 白名单:非 str account_id 时拒绝执行(决策 8)。"""
        result = cascade_revoke_offline_login_bindings(123)  # type: ignore[arg-type]
        assert result["revoked"] == 0
        assert result["skipped"] == 0
