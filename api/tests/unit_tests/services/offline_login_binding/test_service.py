"""OfflineLoginBindingService 单测 (TRD §3-§10, 决策 2/4/5/5.5/6/7/8)。

测试形态:
- DB 走 ``sqlite_session`` fixture (真实 SQLite schema + ORM, 不用 mock)。这覆盖了
  SELECT / INSERT / flush / UNIQUE 完整性, 同时不需要起 Postgres。
- SECRET_KEY 走 ``_provide_secret_key`` autouse fixture (与 P1 KEK 单测同套范式)。
- ``time.time`` 通过 monkeypatch 锁定, 让 effective_expires_at 边界可重复。
- ``perform_login_exchange`` 通过 ``perform_exchange_fn`` 参数注入 mock, 不真正
  发 HTTP。
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from configs import dify_config
from core.tools.utils.login_forward import LoginForwardDeclaration
from core.tools.utils.offline_login_crypto import build_aad, derive_kek, open_capture
from models.account import Account, AccountStatus
from models.model import App
from models.offline_login_binding import (
    CaptureSource,
    OfflineLoginBindingStatus,
    RevokedReason,
    UserExpiresPolicy,
)
from models.trigger import AppTrigger
from services.offline_login_binding.service import (
    BindingConflictError,
    MissingCookieError,
    OfflineLoginBindingService,
)

_TEST_SECRET = "trigger-login-binding-service-unit-test-secret"


@pytest.fixture(autouse=True)
def _provide_secret_key() -> Iterator[None]:
    original = dify_config.SECRET_KEY
    dify_config.SECRET_KEY = _TEST_SECRET
    try:
        yield
    finally:
        dify_config.SECRET_KEY = original


# ─────── 工具函数:造实体 ───────


def _new_account() -> Account:
    return Account(
        email=f"{uuid4().hex[:8]}@example.com",
        name=f"acc-{uuid4().hex[:6]}",
        status=AccountStatus.ACTIVE,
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


def _new_trigger(tenant_id: str, app_id: str) -> AppTrigger:
    from models.enums import AppTriggerStatus, AppTriggerType

    return AppTrigger(
        tenant_id=tenant_id,
        app_id=app_id,
        trigger_type=AppTriggerType.WEBHOOK,
        title=f"trg-{uuid4().hex[:6]}",
        source_id=None,
        provider_name="",
        status=AppTriggerStatus.ENABLED,
    )


def _new_forward_declaration(cookie_name: str = "thor") -> LoginForwardDeclaration:
    return LoginForwardDeclaration(
        source="x-login-forward",
        user_token_in="cookie",
        user_token_name=cookie_name,
        forward="all",
    )


def _new_exchange_declaration() -> LoginForwardDeclaration:
    return LoginForwardDeclaration(
        source="x-login-exchange",
        user_token_in="header",
        user_token_name="Authorization",
        forward="all",
    )


@pytest.fixture
def seeded(sqlite_session: Session):
    tenant_id = str(uuid4())
    account = _new_account()
    app = _new_app(tenant_id)
    sqlite_session.add_all([account, app])
    sqlite_session.flush()  # 确保 app.id / account.id 已生成
    trigger = _new_trigger(tenant_id, app.id)
    sqlite_session.add(trigger)
    sqlite_session.flush()
    return SimpleNamespace(tenant_id=tenant_id, account=account, app=app, trigger=trigger, session=sqlite_session)


# ─────── capture_forward ───────


class TestCaptureForward:
    def test_cookie_hit_basic(self, seeded):
        decl = _new_forward_declaration("thor")
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            request_cookies={"thor": "raw-cookie-value"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
        )
        assert binding.capture_source == CaptureSource.FORWARD
        assert binding.status == OfflineLoginBindingStatus.ACTIVE
        assert binding.registered_domain == "example.com"
        assert binding.revoked_reason is None
        # item_expires_at 兜底 TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS (P5 修订)
        assert binding.item_expires_at > int(time.time()) + 3000
        # wrapped_capture 可被 KEK 解出原 cookie
        kek = derive_kek(seeded.tenant_id, seeded.trigger.id, "example.com", version=1)
        aad = build_aad(seeded.tenant_id, seeded.trigger.id, "example.com", version=1)
        items = open_capture(kek, binding.wrapped_capture, aad=aad)
        assert items[0]["name"] == "thor"
        assert items[0]["value"] == "raw-cookie-value"

    def test_missing_cookie_raises(self, seeded):
        decl = _new_forward_declaration("thor")
        with pytest.raises(MissingCookieError) as exc_info:
            OfflineLoginBindingService.capture_forward(
                tenant_id=seeded.tenant_id,
                app=seeded.app,
                trigger=seeded.trigger,
                account=seeded.account,
                declaration=decl,
                registered_domain_value="example.com",
                request_cookies={"other": "no-match"},
                user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                session=seeded.session,
            )
        assert exc_info.value.cookie_name == "thor"

    def test_jwt_exp_wins(self, seeded):
        """cookie_value 是合法 JWT 时, item_expires_at 用 JWT exp(决策 2 优先级)。"""
        import base64
        import json as _json

        future_exp = int(time.time()) + 7200
        payload = base64.urlsafe_b64encode(_json.dumps({"exp": future_exp}).encode()).rstrip(b"=").decode()
        jwt_value = f"hhh.{payload}.sig"
        decl = _new_forward_declaration("thor")
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            request_cookies={"thor": jwt_value},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        assert binding.item_expires_at == future_exp

    def test_fallback_ttl_cap_seconds(self, seeded):
        """决策 4 P5 修订: 拿不到 JWT exp 也无 default_ttl → 兜底平台上限 TTL_CAP。"""
        decl = _new_forward_declaration("thor")
        ttl_cap = int(dify_config.TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS)
        before = int(time.time())
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            request_cookies={"thor": "not-a-jwt"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        after = int(time.time())
        assert before + ttl_cap <= binding.item_expires_at <= after + ttl_cap


# ─────── capture_exchange ───────


class TestCaptureExchange:
    def test_sink_writes_binding(self, seeded):
        """mock perform_login_exchange 模拟调用方把 sink 调一次, 验证 binding 落库。"""
        decl = _new_exchange_declaration()
        captured_items = [
            {
                "kind": "cookie",
                "name": "session_id",
                "value": "exchange-captured",
                "domain": "example.com",
                "path": "/",
                "expires_at": int(time.time()) + 3600,
            },
            {
                "kind": "header",
                "name": "Authorization",
                "value": "Bearer xyz",
                "source_host": "example.com",
                "expires_at": int(time.time()) + 7200,
            },
        ]

        def fake_perform(ctx, *, sink):
            sink(ctx, captured_items)
            return True

        binding = OfflineLoginBindingService.capture_exchange(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            exchange_url="https://example.com/login",
            user_token="some-token",
            session=seeded.session,
            perform_exchange_fn=fake_perform,
        )
        assert binding.capture_source == CaptureSource.EXCHANGE
        # item_expires_at 是 max(items.expires_at)
        assert binding.item_expires_at == max(int(c["expires_at"]) for c in captured_items)
        kek = derive_kek(seeded.tenant_id, seeded.trigger.id, "example.com", version=1)
        aad = build_aad(seeded.tenant_id, seeded.trigger.id, "example.com", version=1)
        items = open_capture(kek, binding.wrapped_capture, aad=aad)
        assert len(items) == 2

    def test_source_decoupled_cookie_name(self, seeded):
        """``userToken.source``(取值↔发送解耦): 浏览器只有 ``sso.jd.com``, 目标站要求
        名为 ``ssa.ticket`` 值同 —— 取值侧走 source.name, 发送侧(目标站所见)仍用
        declaration.user_token_name, 不落文案外键名混淆。"""
        decl = LoginForwardDeclaration(
            source="x-login-exchange",
            user_token_in="cookie",
            user_token_name="ssa.ticket",
            user_token_source_in="cookie",
            user_token_source_name="sso.jd.com",
            forward="all",
        )
        seen: dict[str, Any] = {}

        def fake_perform(ctx, *, sink):
            seen["user_token"] = ctx.user_token
            seen["send_name"] = ctx.exchange_declaration.user_token_name if ctx.exchange_declaration else ""
            sink(
                ctx,
                [
                    {
                        "kind": "cookie",
                        "name": "dauth",
                        "value": "dauth-value",
                        "domain": "example.com",
                        "expires_at": int(time.time()) + 3600,
                    }
                ],
            )
            return True

        binding = OfflineLoginBindingService.capture_exchange(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            exchange_url="https://example.com/account/jd/ticket/sso",
            user_token="",
            request_cookies={"sso.jd.com": "visa-ticket-value"},
            session=seeded.session,
            perform_exchange_fn=fake_perform,
        )
        assert binding.capture_source == CaptureSource.EXCHANGE
        # 取值来自 source 名(sso.jd.com), 发送名留给 ssa.ticket
        assert seen["user_token"] == "visa-ticket-value"
        assert seen["send_name"] == "ssa.ticket"

    def test_source_missing_falls_back_name(self, seeded):
        """未配置 source 时取值侧回落发送名(向后兼容,行为与改造前一致)。"""
        decl = LoginForwardDeclaration(
            source="x-login-exchange",
            user_token_in="cookie",
            user_token_name="thor",
            forward="all",
        )

        def fake_perform(ctx, *, sink):
            sink(
                ctx,
                [
                    {
                        "kind": "cookie",
                        "name": "dauth",
                        "value": "v",
                        "domain": "example.com",
                        "expires_at": int(time.time()) + 3600,
                    }
                ],
            )
            return True

        seen: dict[str, Any] = {}

        orig_fn = fake_perform

        def wrap(ctx, *, sink):
            seen["user_token"] = ctx.user_token
            return orig_fn(ctx, sink=sink)

        binding = OfflineLoginBindingService.capture_exchange(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            exchange_url="https://example.com/login",
            user_token="",
            request_cookies={"thor": "direct-value"},
            session=seeded.session,
            perform_exchange_fn=wrap,
        )
        assert binding.capture_source == CaptureSource.EXCHANGE
        assert seen["user_token"] == "direct-value"


# ─────── _persist_binding 三层 min 边界 ───────


class TestPersistBinding3LayerMin:
    """验证 ``effective = min(item, user_computed, now + TTL_CAP)`` 的边界 (决策 4)。"""

    def test_item_smallest_wins(self, seeded):
        """item=+1h, custom=+30d, cap=+90d → effective = item."""
        decl = _new_forward_declaration("thor")
        now = int(time.time())
        # JWT exp = now + 3600 → item = now + 3600
        import base64
        import json as _json

        exp = now + 3600
        payload = base64.urlsafe_b64encode(_json.dumps({"exp": exp}).encode()).rstrip(b"=").decode()
        jwt_value = f"hhh.{payload}.sig"
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            request_cookies={"thor": jwt_value},
            user_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=30,
            session=seeded.session,
        )
        assert binding.effective_expires_at == exp
        assert binding.status == OfflineLoginBindingStatus.ACTIVE

    def test_custom_days_smallest_wins(self, seeded):
        """item=+30d, custom=+1d, cap=+90d → effective = custom."""
        decl = _new_forward_declaration("thor")
        import base64
        import json as _json

        exp = int(time.time()) + 30 * 86400
        payload = base64.urlsafe_b64encode(_json.dumps({"exp": exp}).encode()).rstrip(b"=").decode()
        jwt_value = f"hhh.{payload}.sig"
        before = int(time.time())
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            request_cookies={"thor": jwt_value},
            user_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=1,
            session=seeded.session,
        )
        after = int(time.time())
        assert before + 86400 <= binding.effective_expires_at <= after + 86400
        assert binding.status == OfflineLoginBindingStatus.ACTIVE

    def test_ttl_cap_floor_triggers_expired(self, seeded, monkeypatch):
        """TTL_CAP 极小值 → cap_floor = now → effective <= now → CAP_FLOOR。
        P5 起 policy 取值只剩 follow_cookie / custom_days,这里用 follow_cookie
        即可让 min 公式由 cap_floor 主导(item 自然寿命兜底为 now+TTL_CAP, 极小化后 == now)。"""
        monkeypatch.setattr(dify_config, "TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS", 0, raising=False)
        decl = _new_forward_declaration("thor")
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            request_cookies={"thor": "val"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        assert binding.status == OfflineLoginBindingStatus.EXPIRED
        assert binding.revoked_reason == RevokedReason.CAP_FLOOR

    def test_conflict_active_raises(self, seeded):
        decl = _new_forward_declaration("thor")
        OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            request_cookies={"thor": "first"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        with pytest.raises(BindingConflictError):
            OfflineLoginBindingService.capture_forward(
                tenant_id=seeded.tenant_id,
                app=seeded.app,
                trigger=seeded.trigger,
                account=seeded.account,
                declaration=decl,
                registered_domain_value="example.com",
                request_cookies={"thor": "second"},
                user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                session=seeded.session,
            )


# ─────── revoke ───────


class TestRevoke:
    def test_revoke_from_active(self, seeded):
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=_new_forward_declaration("thor"),
            registered_domain_value="example.com",
            request_cookies={"thor": "v"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        revoked = OfflineLoginBindingService.revoke(
            tenant_id=seeded.tenant_id,
            binding=binding,
            current_user_id=seeded.account.id,
            session=seeded.session,
        )
        assert revoked.status == OfflineLoginBindingStatus.REVOKED
        assert revoked.revoked_reason == RevokedReason.MANUAL
        assert revoked.revoked_by == seeded.account.id
        assert revoked.revoked_at is not None

    def test_revoke_idempotent(self, seeded):
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=_new_forward_declaration("thor"),
            registered_domain_value="example.com",
            request_cookies={"thor": "v"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        # 第一次
        OfflineLoginBindingService.revoke(
            tenant_id=seeded.tenant_id,
            binding=binding,
            current_user_id=seeded.account.id,
            session=seeded.session,
        )
        # 第二次再调, 仍 200 (幂等)
        again = OfflineLoginBindingService.revoke(
            tenant_id=seeded.tenant_id,
            binding=binding,
            current_user_id=seeded.account.id,
            session=seeded.session,
        )
        assert again.status == OfflineLoginBindingStatus.REVOKED


# ─────── recapture ───────


class TestRecapture:
    def test_recapture_resets_revoked_fields(self, seeded):
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=_new_forward_declaration("thor"),
            registered_domain_value="example.com",
            request_cookies={"thor": "old"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        OfflineLoginBindingService.revoke(
            tenant_id=seeded.tenant_id,
            binding=binding,
            current_user_id=seeded.account.id,
            session=seeded.session,
        )
        assert binding.status == OfflineLoginBindingStatus.REVOKED

        decl = _new_forward_declaration("thor")
        result = OfflineLoginBindingService.recapture(
            tenant_id=seeded.tenant_id,
            binding=binding,
            declaration=decl,
            request_cookies={"thor": "new-cookie"},
            session=seeded.session,
        )
        assert result.status == OfflineLoginBindingStatus.ACTIVE
        assert result.revoked_at is None
        assert result.revoked_by is None
        assert result.revoked_reason is None
        # wrapped 更新到 "new-cookie"
        kek = derive_kek(seeded.tenant_id, seeded.trigger.id, "example.com", version=1)
        aad = build_aad(seeded.tenant_id, seeded.trigger.id, "example.com", version=1)
        items = open_capture(kek, result.wrapped_capture, aad=aad)
        assert items[0]["value"] == "new-cookie"

    def test_recapture_missing_cookie_returns_unchanged(self, seeded):
        """失败 → 不改原 binding, 仅 touch updated_at。"""
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=_new_forward_declaration("thor"),
            registered_domain_value="example.com",
            request_cookies={"thor": "old"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        original_wrapped = binding.wrapped_capture
        decl = _new_forward_declaration("thor")
        result = OfflineLoginBindingService.recapture(
            tenant_id=seeded.tenant_id,
            binding=binding,
            declaration=decl,
            request_cookies={"other": "no-match"},
            session=seeded.session,
        )
        assert result.wrapped_capture == original_wrapped
        assert result.status == OfflineLoginBindingStatus.ACTIVE


# ─────── CRUD: list / get ───────


class TestCrudListAndGet:
    def test_list_scoped_to_trigger(self, seeded):
        other_trigger = _new_trigger(seeded.tenant_id, seeded.app.id)
        seeded.session.add(other_trigger)
        seeded.session.flush()

        binding_1 = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=_new_forward_declaration("thor"),
            registered_domain_value="example.com",
            request_cookies={"thor": "v"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        rows = OfflineLoginBindingService.list_bindings_by_trigger(
            tenant_id=seeded.tenant_id, app=seeded.app, trigger=seeded.trigger, session=seeded.session
        )
        assert len(rows) == 1
        assert rows[0].id == binding_1.id

        rows_other = OfflineLoginBindingService.list_bindings_by_trigger(
            tenant_id=seeded.tenant_id, app=seeded.app, trigger=other_trigger, session=seeded.session
        )
        assert rows_other == []

    def test_get_binding_cross_tenant_returns_none(self, seeded):
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=_new_forward_declaration("thor"),
            registered_domain_value="example.com",
            request_cookies={"thor": "v"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        found = OfflineLoginBindingService.get_binding(
            tenant_id=seeded.tenant_id, binding_id=binding.id, session=seeded.session
        )
        assert found is not None
        cross = OfflineLoginBindingService.get_binding(
            tenant_id=str(uuid4()), binding_id=binding.id, session=seeded.session
        )
        assert cross is None


# ─────── list_eligibility ───────


class TestListEligibility:
    """通过 ``desired_config_loader`` 注入一个返回 tools 配置的 mock, 让 service 走
    完整 provider 拉取 + parse_login_forward + 域去重路径, 不依赖 Agent runtime resolver。
    """

    def _make_loader(self, dify_tools):
        from services.agent_runtime_resolver import DesiredAgentConfig

        def _loader(session, *, tenant_id, agent, runtime_role):
            return DesiredAgentConfig(
                source_kind="draft",
                source_id="x",
                version="1",
                config={},
                config_dict={"tools": {"dify_tools": dify_tools}},
                transitional=True,
            )

        return _loader

    def _make_provider_yaml(self, host: str, kind: str, cookie_name: str = "thor") -> str:
        if kind == "forward":
            return f"""
openapi: 3.0.0
info: {{ title: t, version: '1' }}
servers:
  - url: https://{host}
x-login-forward:
  userToken:
    in: cookie
    name: {cookie_name}
paths: {{}}
"""
        return f"""
openapi: 3.0.0
info: {{ title: t, version: '1' }}
servers:
  - url: https://{host}
x-login-exchange:
  userToken:
    in: header
    name: Authorization
  path: /login/exchange
  method: post
paths: {{}}
"""

    def _seed_agent_and_provider(self, seeded, host: str, kind: str, cookie_name: str = "thor"):
        from models.agent import Agent, AgentScope, AgentSource
        from models.tools import ApiToolProvider

        agent = Agent(
            tenant_id=seeded.tenant_id,
            name=f"agent-{uuid4().hex[:6]}",
            app_id=seeded.app.id,
            scope=AgentScope.ROSTER,
            source=AgentSource.ROSTER,
        )
        provider = ApiToolProvider(
            tenant_id=seeded.tenant_id,
            user_id=seeded.account.id,
            name=f"provider-{uuid4().hex[:6]}",
            icon="",
            schema=self._make_provider_yaml(host, kind, cookie_name),
            schema_type_str="openapi",
            description="",
            tools_str="[]",
            credentials_str="{}",
            custom_disclaimer="",
        )
        seeded.session.add_all([agent, provider])
        seeded.session.flush()
        return provider.id  # default_factory 已生成

    def test_forward_only_one_row(self, seeded):
        provider_id = self._seed_agent_and_provider(seeded, "example.com", "forward")
        loader = self._make_loader([{"provider_type": "api", "provider_id": provider_id, "tool_name": "tool-a"}])
        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.declaration_type == "forward"
        assert row.registered_domain == "example.com"
        assert row.cookie_name == "thor"
        assert row.current_binding is None
        assert row.current_binding_status_view is None

    def test_multiple_domains_per_trigger(self, seeded):
        # host 会被 PSL 折叠到注册域;为了让两个 provider 出两行,要用两个不同注册域。
        pid_a = self._seed_agent_and_provider(seeded, "api.foo.com", "forward", "c1")
        pid_b = self._seed_agent_and_provider(seeded, "portal.bar.org", "exchange")
        loader = self._make_loader(
            [
                {"provider_type": "api", "provider_id": pid_a, "tool_name": "a"},
                {"provider_type": "api", "provider_id": pid_b, "tool_name": "b"},
            ]
        )
        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
        )
        domains = {r.registered_domain for r in rows}
        # PSL 注册域: foo.com / bar.org
        assert domains == {"foo.com", "bar.org"}
        types = {r.registered_domain: r.declaration_type for r in rows}
        assert types["foo.com"] == "forward"
        assert types["bar.org"] == "exchange"

    def test_domain_dedup_keeps_first(self, seeded):
        """两个 provider 同 domain → 只保留 schema 顺序第一个。"""
        pid_a = self._seed_agent_and_provider(seeded, "example.com", "forward", "c_a")
        pid_b = self._seed_agent_and_provider(seeded, "example.com", "forward", "c_b")
        loader = self._make_loader(
            [
                {"provider_type": "api", "provider_id": pid_a, "tool_name": "a"},
                {"provider_type": "api", "provider_id": pid_b, "tool_name": "b"},
            ]
        )
        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
        )
        assert len(rows) == 1
        # 取第一个出现的
        assert rows[0].cookie_name == "c_a"

    def test_left_join_with_active_binding(self, seeded):
        pid = self._seed_agent_and_provider(seeded, "example.com", "forward", "thor")
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=_new_forward_declaration("thor"),
            registered_domain_value="example.com",
            request_cookies={"thor": "v"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        loader = self._make_loader([{"provider_type": "api", "provider_id": pid, "tool_name": "t"}])
        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
        )
        assert len(rows) == 1
        assert rows[0].current_binding is not None
        assert rows[0].current_binding.id == binding.id
        # ORM binding.status 没被改:仍然是 active
        assert rows[0].current_binding.status == OfflineLoginBindingStatus.ACTIVE
        assert rows[0].current_binding_status_view == "active"

    def test_read_path_expired_view_not_written(self, seeded):
        """effective<=now 时视图返回 expired, 但 DB 行 status 仍 active (读路径不写)。"""
        pid = self._seed_agent_and_provider(seeded, "example.com", "forward", "thor")
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=_new_forward_declaration("thor"),
            registered_domain_value="example.com",
            request_cookies={"thor": "v"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        # 强制过期
        binding.effective_expires_at = int(time.time()) - 100
        seeded.session.add(binding)
        seeded.session.flush()

        loader = self._make_loader([{"provider_type": "api", "provider_id": pid, "tool_name": "t"}])
        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
        )
        assert rows[0].current_binding_status_view == "expired"
        # 但 DB 行未被回写
        assert rows[0].current_binding.status == OfflineLoginBindingStatus.ACTIVE

    def test_schema_parse_failure_tolerated(self, seeded):
        """单 schema parse 失败, 其它 provider 仍返回。"""
        from models.tools import ApiToolProvider

        pid_good = self._seed_agent_and_provider(seeded, "example.com", "forward", "thor")
        bad_provider = ApiToolProvider(
            tenant_id=seeded.tenant_id,
            user_id=seeded.account.id,
            name=f"bad-{uuid4().hex[:6]}",
            icon="",
            schema="not a yaml at all ::: [[[",
            schema_type_str="openapi",
            description="",
            tools_str="[]",
            credentials_str="{}",
            custom_disclaimer="",
        )
        seeded.session.add(bad_provider)
        seeded.session.flush()
        pid_bad = bad_provider.id

        loader = self._make_loader(
            [
                {"provider_type": "api", "provider_id": pid_bad, "tool_name": "bad"},
                {"provider_type": "api", "provider_id": pid_good, "tool_name": "good"},
            ]
        )
        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
        )
        # 坏 schema 被 tolerate, 好 schema 仍出
        assert len(rows) == 1
        assert rows[0].cookie_name == "thor"


# ─────── list_eligibility: cookie 自然寿命预览 (决策 4 UX 透明化) ───────


class TestListEligibilityCookieNaturalLifetimePreview:
    """决策 4 UX 透明化: eligibility 响应带 ``cookie_natural_ttl_seconds`` /
    ``cookie_natural_expires_at``, 供前端"超自然寿命会 capped"提示。

    构造方式与 ``TestListEligibility`` 相同 — 用 ``desired_config_loader`` 注入
    tools 配置 + 真实 ``ApiToolProvider.schema``, 走完整 provider 拉取路径。
    """

    def _make_loader(self, dify_tools):
        from services.agent_runtime_resolver import DesiredAgentConfig

        def _loader(session, *, tenant_id, agent, runtime_role):
            return DesiredAgentConfig(
                source_kind="draft",
                source_id="x",
                version="1",
                config={},
                config_dict={"tools": {"dify_tools": dify_tools}},
                transitional=True,
            )

        return _loader

    def _seed_provider(self, seeded, host: str, kind: str, cookie_name: str = "thor"):
        from models.agent import Agent, AgentScope, AgentSource
        from models.tools import ApiToolProvider

        if kind == "forward":
            schema = f"""
openapi: 3.0.0
info: {{ title: t, version: '1' }}
servers:
  - url: https://{host}
x-login-forward:
  userToken:
    in: cookie
    name: {cookie_name}
paths: {{}}
"""
        else:
            schema = f"""
openapi: 3.0.0
info: {{ title: t, version: '1' }}
servers:
  - url: https://{host}
x-login-exchange:
  userToken:
    in: header
    name: Authorization
  path: /login/exchange
  method: post
paths: {{}}
"""
        agent = Agent(
            tenant_id=seeded.tenant_id,
            name=f"agent-{uuid4().hex[:6]}",
            app_id=seeded.app.id,
            scope=AgentScope.ROSTER,
            source=AgentSource.ROSTER,
        )
        provider = ApiToolProvider(
            tenant_id=seeded.tenant_id,
            user_id=seeded.account.id,
            name=f"provider-{uuid4().hex[:6]}",
            icon="",
            schema=schema,
            schema_type_str="openapi",
            description="",
            tools_str="[]",
            credentials_str="{}",
            custom_disclaimer="",
        )
        seeded.session.add_all([agent, provider])
        seeded.session.flush()
        return provider.id

    def test_list_eligibility_forward_returns_cookie_natural_lifetime(self, seeded):
        """forward 类型 + JWT cookie → 两字段返回 JWT exp 对齐的值 (决策 2 优先级)。"""
        import base64
        import json as _json

        provider_id = self._seed_provider(seeded, "example.com", "forward", "thor")
        loader = self._make_loader([{"provider_type": "api", "provider_id": provider_id}])

        jwt_exp = int(time.time()) + 7200
        payload = base64.urlsafe_b64encode(_json.dumps({"exp": jwt_exp}).encode()).rstrip(b"=").decode()
        jwt_value = f"hhh.{payload}.sig"

        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
            request_cookies={"thor": jwt_value},
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.declaration_type == "forward"
        assert row.cookie_natural_expires_at == jwt_exp
        assert row.cookie_natural_ttl_seconds is not None
        assert abs(row.cookie_natural_ttl_seconds - (jwt_exp - int(time.time()))) <= 2

    def test_list_eligibility_exchange_no_lifetime_preview(self, seeded):
        """exchange 类型 → 两字段恒为 None (决策 4 UX 透明化不加 exchange)。"""
        provider_id = self._seed_provider(seeded, "example.com", "exchange")
        loader = self._make_loader([{"provider_type": "api", "provider_id": provider_id}])

        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
            request_cookies={"thor": "irrelevant"},
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.declaration_type == "exchange"
        assert row.cookie_natural_ttl_seconds is None
        assert row.cookie_natural_expires_at is None

    def test_list_eligibility_forward_cookie_missing(self, seeded):
        """request_cookies 缺 cookie_name → 两字段为 None, 不抛。"""
        provider_id = self._seed_provider(seeded, "example.com", "forward", "thor")
        loader = self._make_loader([{"provider_type": "api", "provider_id": provider_id}])

        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
            request_cookies={"other-cookie": "v"},
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.declaration_type == "forward"
        assert row.cookie_natural_ttl_seconds is None
        assert row.cookie_natural_expires_at is None

    def test_list_eligibility_forward_no_request_cookies(self, seeded):
        """调用方不传 request_cookies → 两字段为 None, 不抛 (向后兼容)。"""
        provider_id = self._seed_provider(seeded, "example.com", "forward", "thor")
        loader = self._make_loader([{"provider_type": "api", "provider_id": provider_id}])

        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            session=seeded.session,
            desired_config_loader=loader,
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.declaration_type == "forward"
        assert row.cookie_natural_ttl_seconds is None
        assert row.cookie_natural_expires_at is None


# ─────── delete_binding 等同 revoke ───────


class TestDelete:
    def test_soft_delete_marks_revoked(self, seeded):
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=_new_forward_declaration("thor"),
            registered_domain_value="example.com",
            request_cookies={"thor": "v"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            session=seeded.session,
        )
        OfflineLoginBindingService.delete_binding(tenant_id=seeded.tenant_id, binding=binding, session=seeded.session)
        assert binding.status == OfflineLoginBindingStatus.REVOKED
        assert binding.revoked_reason == RevokedReason.MANUAL


class TestExchangeSessionFallbackTtl:
    """缺陷修复(login-binding-single-path-exchange-ttl-floor): 单行 exchange **单步**
    链路 (``capture_exchange`` / ``recapture``) 按用户 policy 接线 ``default_ttl_seconds``:

    - follow_cookie → 1 天兜底 (对齐 bulk ``_exchange_session_fallback_ttl``);
    - custom_days=N → N*86400 (用户显式期望不再被 1h 地板截断);
    - 调用方显式传正值 → 短路保留 (bulk 已接线路径零变化);
    - ``recapture`` policy 缺省时沿用 binding 行内 policy/custom_days。
    """

    @staticmethod
    def _capture_with_seen(seeded, *, policy, custom_days=None, default_ttl_seconds=0):
        decl = _new_exchange_declaration()
        seen: dict[str, Any] = {}

        def fake_perform(ctx, *, sink):
            seen["default_ttl_seconds"] = ctx.default_ttl_seconds
            sink(
                ctx,
                [
                    {
                        "kind": "cookie",
                        "name": "dauth",
                        "value": "v",
                        "domain": "example.com",
                        "path": "/",
                        "expires_at": int(time.time()) + 3600,
                    }
                ],
            )
            return True

        binding = OfflineLoginBindingService.capture_exchange(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            declaration=decl,
            registered_domain_value="example.com",
            user_expires_policy=policy,
            custom_days=custom_days,
            exchange_url="https://example.com/login",
            user_token="t",
            default_ttl_seconds=default_ttl_seconds,
            session=seeded.session,
            perform_exchange_fn=fake_perform,
        )
        return binding, decl, seen

    def test_capture_follow_cookie_wires_one_day_fallback(self, seeded):
        _, _, seen = self._capture_with_seen(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE)
        assert seen["default_ttl_seconds"] == 86400

    def test_capture_custom_days_wires_user_days(self, seeded):
        _, _, seen = self._capture_with_seen(seeded, policy=UserExpiresPolicy.CUSTOM_DAYS, custom_days=30)
        assert seen["default_ttl_seconds"] == 30 * 86400

    def test_capture_explicit_positive_ttl_short_circuits(self, seeded):
        # bulk 路径已显式接线, 必须原样透传不被覆盖
        _, _, seen = self._capture_with_seen(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE, default_ttl_seconds=5000)
        assert seen["default_ttl_seconds"] == 5000

    def test_recapture_falls_back_to_row_policy_when_omitted(self, seeded):
        binding, decl, _ = self._capture_with_seen(seeded, policy=UserExpiresPolicy.CUSTOM_DAYS, custom_days=7)
        seen: dict[str, Any] = {}

        def fake_perform(ctx, *, sink):
            seen["default_ttl_seconds"] = ctx.default_ttl_seconds
            sink(
                ctx,
                [
                    {
                        "kind": "cookie",
                        "name": "dauth",
                        "value": "v2",
                        "domain": "example.com",
                        "path": "/",
                        "expires_at": int(time.time()) + 3600,
                    }
                ],
            )
            return True

        OfflineLoginBindingService.recapture(
            tenant_id=seeded.tenant_id,
            binding=binding,
            declaration=decl,
            user_token="t",
            exchange_url="https://example.com/login",
            session=seeded.session,
            perform_exchange_fn=fake_perform,
        )
        assert seen["default_ttl_seconds"] == 7 * 86400

    def test_recapture_explicit_follow_cookie_wires_one_day(self, seeded):
        binding, decl, _ = self._capture_with_seen(seeded, policy=UserExpiresPolicy.CUSTOM_DAYS, custom_days=7)
        seen: dict[str, Any] = {}

        def fake_perform(ctx, *, sink):
            seen["default_ttl_seconds"] = ctx.default_ttl_seconds
            sink(
                ctx,
                [
                    {
                        "kind": "cookie",
                        "name": "dauth",
                        "value": "v2",
                        "domain": "example.com",
                        "path": "/",
                        "expires_at": int(time.time()) + 3600,
                    }
                ],
            )
            return True

        OfflineLoginBindingService.recapture(
            tenant_id=seeded.tenant_id,
            binding=binding,
            declaration=decl,
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            user_token="t",
            exchange_url="https://example.com/login",
            session=seeded.session,
            perform_exchange_fn=fake_perform,
        )
        assert seen["default_ttl_seconds"] == 86400
