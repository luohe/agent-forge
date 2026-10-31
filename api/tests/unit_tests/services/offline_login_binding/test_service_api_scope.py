"""OfflineLoginBindingService — service_api scope 门禁单测 (M2 / ADR 决策 1/2, 后端 TRD §6)。

锁定不变量:
1. **四维隔离**: 显式 scope 入口 (``scope_type='service_api'``, ``scope_id=app.id``)
   与 trigger 面板在 PG 行、唯一约束、Redis preview payload、KEK 盐四个维度完全隔离。
2. **声明源角色分发**: service_api 面板 eligibility / capture 走
   ``load_desired_config(PUBLISHED)`` (发布态); trigger 面板缺省 PREVIEW 不动 (TRD §6)。
3. **preview token 归属校验**: service_api token `scope_id != app.id` →
   ``PreviewNotFoundError`` (资源隐藏, 跨 app 不复用)。
4. **旧 token 兼容**: 仅含 ``trigger_id`` 键的 M1 前 token confirm 仍落 trigger 行。
5. Console serializer (service_api 形态) 行带 ``scope_type``/``scope_id``,
   **无** ``trigger_id`` 键; ``_load_binding_or_404`` 对 trigger 行/跨 app 行 404。
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from configs import dify_config
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.tools.utils import trigger_login_capture_preview
from core.tools.utils.login_forward import LoginForwardDeclaration
from core.tools.utils.offline_login_crypto import build_aad, derive_kek, open_capture
from models.account import Account, AccountStatus
from models.model import App
from models.offline_login_binding import (
    CaptureSource,
    OfflineLoginBindingScope,
    OfflineLoginBindingStatus,
    UserExpiresPolicy,
)
from models.trigger import AppTrigger
from services.offline_login_binding.service import (
    BindingConflictError,
    OfflineLoginBindingService,
    PreviewNotFoundError,
)

_TEST_SECRET = "offline-login-scope-unit-test-secret"

_SCOPE = OfflineLoginBindingScope.SERVICE_API


@pytest.fixture(autouse=True)
def _provide_secret_key() -> Iterator[None]:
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


def _forward_decl(cookie_name: str = "thor") -> LoginForwardDeclaration:
    return LoginForwardDeclaration(
        source="x-login-forward",
        user_token_in="cookie",
        user_token_name=cookie_name,
        forward="all",
    )


@pytest.fixture
def seeded(sqlite_session: Session):
    tenant_id = str(uuid4())
    account = _new_account()
    app = _new_app(tenant_id)
    sqlite_session.add_all([account, app])
    sqlite_session.flush()
    trigger = _new_trigger(tenant_id, app.id)
    sqlite_session.add(trigger)
    sqlite_session.flush()
    return SimpleNamespace(tenant_id=tenant_id, account=account, app=app, trigger=trigger, session=sqlite_session)


# ─────── In-memory preview store (全 kwargs 透传, 供 scope 键位断言) ───────


class _InMemoryPreviewStore:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], dict] = {}

    def write(self, **kwargs) -> str:
        tenant_id = str(kwargs.pop("tenant_id"))
        token = f"tok-{uuid4().hex[:12]}"
        self.store[(tenant_id, token)] = dict(kwargs)
        return token

    def read(self, *, tenant_id: str, preview_token: str) -> dict | None:
        return self.store.get((tenant_id, preview_token))

    def delete(self, *, tenant_id: str, preview_token: str) -> None:
        self.store.pop((tenant_id, preview_token), None)


@pytest.fixture
def in_memory_preview(monkeypatch):
    store = _InMemoryPreviewStore()
    monkeypatch.setattr(trigger_login_capture_preview, "write_capture_preview", lambda **kw: store.write(**kw))
    monkeypatch.setattr(trigger_login_capture_preview, "read_capture_preview", lambda **kw: store.read(**kw))
    monkeypatch.setattr(trigger_login_capture_preview, "delete_capture_preview", lambda **kw: store.delete(**kw))
    return store


def _service_api_kwargs(seeded) -> dict:
    return {"scope_type": _SCOPE, "scope_id": seeded.app.id}


# ─────── 1. capture/persist 四维隔离 ───────


class TestCaptureScopeIsolation:
    def test_service_api_row_columns_and_kek_salt(self, seeded):
        """scope 两列写入正确; KEK 盐 = app.id (可用 app.id 派生 KEK 解出明文)。"""
        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            declaration=_forward_decl(),
            registered_domain_value="apm.example.com",
            request_cookies={"thor": "raw-cookie-value"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
            **_service_api_kwargs(seeded),
        )
        assert binding.scope_type == _SCOPE
        assert binding.scope_id == seeded.app.id
        assert binding.app_id == seeded.app.id  # 应用层不变式 app_id == scope_id
        # KEK 盐用行内 scope_id (= app.id) — 证明全链路以行内字段推导 (决策 2)。
        kek = derive_kek(seeded.tenant_id, seeded.app.id, "apm.example.com", version=1)
        aad = build_aad(seeded.tenant_id, seeded.app.id, "apm.example.com", version=1)
        items = open_capture(kek, binding.wrapped_capture, aad=aad)
        assert items[0]["name"] == "thor"
        assert items[0]["value"] == "raw-cookie-value"

    def test_same_domain_dual_scope_coexists(self, seeded):
        """UNIQUE(tenant, scope_type, scope_id, domain): 同域双 scope 行共存。"""
        decl = _forward_decl()
        base = {
            "tenant_id": seeded.tenant_id,
            "app": seeded.app,
            "account": seeded.account,
            "declaration": decl,
            "registered_domain_value": "apm.example.com",
            "request_cookies": {"thor": "v1"},
            "user_expires_policy": UserExpiresPolicy.FOLLOW_COOKIE,
            "custom_days": None,
            "session": seeded.session,
        }
        tri = OfflineLoginBindingService.capture_forward(trigger=seeded.trigger, **base)
        svc = OfflineLoginBindingService.capture_forward(**_service_api_kwargs(seeded), **base)
        assert tri.scope_type == OfflineLoginBindingScope.TRIGGER
        assert tri.scope_id == seeded.trigger.id
        assert svc.scope_type == _SCOPE
        assert svc.scope_id == seeded.app.id
        assert tri.id != svc.id

    def test_conflict_within_same_scope_only(self, seeded):
        """同 scope 同域第二次捕获 409; 不同 scope 不冲突 (上个用例已覆盖双方向)。"""
        decl = _forward_decl()
        base = {
            "tenant_id": seeded.tenant_id,
            "app": seeded.app,
            "account": seeded.account,
            "declaration": decl,
            "registered_domain_value": "apm.example.com",
            "request_cookies": {"thor": "v1"},
            "user_expires_policy": UserExpiresPolicy.FOLLOW_COOKIE,
            "custom_days": None,
            "session": seeded.session,
        }
        OfflineLoginBindingService.capture_forward(**_service_api_kwargs(seeded), **base)
        with pytest.raises(BindingConflictError):
            OfflineLoginBindingService.capture_forward(**_service_api_kwargs(seeded), **base)

    def test_list_bindings_by_scope_filters(self, seeded):
        decl = _forward_decl()
        base = {
            "tenant_id": seeded.tenant_id,
            "app": seeded.app,
            "account": seeded.account,
            "declaration": decl,
            "request_cookies": {"thor": "v1"},
            "user_expires_policy": UserExpiresPolicy.FOLLOW_COOKIE,
            "custom_days": None,
            "session": seeded.session,
        }
        tri = OfflineLoginBindingService.capture_forward(
            trigger=seeded.trigger, registered_domain_value="a.example.com", **base
        )
        svc = OfflineLoginBindingService.capture_forward(
            registered_domain_value="b.example.com",
            **{
                **base,
                **_service_api_kwargs(seeded),
            },
        )
        service_api_rows = OfflineLoginBindingService.list_bindings_by_scope(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            scope_type=_SCOPE,
            scope_id=seeded.app.id,
            session=seeded.session,
        )
        assert [b.id for b in service_api_rows] == [svc.id]
        trigger_rows = OfflineLoginBindingService.list_bindings_by_trigger(
            tenant_id=seeded.tenant_id, app=seeded.app, trigger=seeded.trigger, session=seeded.session
        )
        assert [b.id for b in trigger_rows] == [tri.id]


# ─────── 2. eligibility 角色分发 ───────


class TestEligibilityRoleDispatch:
    def _seed_agent_and_provider(self, seeded, host: str):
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
            schema=f"""
openapi: 3.0.0
info: {{ title: t, version: '1' }}
servers:
  - url: https://{host}
x-login-forward:
  userToken:
    in: cookie
    name: thor
paths: {{}}
""",
            schema_type_str="openapi",
            description="",
            tools_str="[]",
            credentials_str="{}",
            custom_disclaimer="",
        )
        seeded.session.add_all([agent, provider])
        seeded.session.flush()
        return provider.id

    def _make_loader(self, dify_tools, role_seen: list):
        from services.agent_runtime_resolver import DesiredAgentConfig

        def _loader(session, *, tenant_id, agent, runtime_role):
            role_seen.append(runtime_role)
            return DesiredAgentConfig(
                source_kind="draft",
                source_id="x",
                version="1",
                config={},
                config_dict={"tools": {"dify_tools": dify_tools}},
                transitional=True,
            )

        return _loader

    def test_service_api_uses_published_and_joins_service_api_binding(self, seeded):
        """scope=service_api: loader 拿到 PUBLISHED; current_binding JOIN 的是 scope 自身行。"""
        # host/域统一为注册域 "example.com" (子域会被 PSL 折叠, JOIN 谓词按注册域)。
        provider_id = self._seed_agent_and_provider(seeded, "example.com")
        role_seen: list = []
        loader = self._make_loader(
            [{"provider_type": "api", "provider_id": provider_id, "tool_name": "tool-a"}], role_seen
        )
        # 预置双 scope 行, 同名域 — 验证 JOIN 谓词含 scope。
        decl = _forward_decl()
        base = {
            "tenant_id": seeded.tenant_id,
            "app": seeded.app,
            "account": seeded.account,
            "declaration": decl,
            "registered_domain_value": "example.com",
            "request_cookies": {"thor": "v1"},
            "user_expires_policy": UserExpiresPolicy.FOLLOW_COOKIE,
            "custom_days": None,
            "session": seeded.session,
        }
        tri = OfflineLoginBindingService.capture_forward(trigger=seeded.trigger, **base)
        svc = OfflineLoginBindingService.capture_forward(**_service_api_kwargs(seeded), **base)

        rows = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            desired_config_loader=loader,
            session=seeded.session,
            **_service_api_kwargs(seeded),
            runtime_role=RuntimeRole.PUBLISHED,
        )
        assert role_seen == [RuntimeRole.PUBLISHED]
        assert len(rows) == 1
        assert rows[0].current_binding is not None
        assert rows[0].current_binding.id == svc.id  # 不是 trigger 行

        role_seen.clear()
        rows_trigger = OfflineLoginBindingService.list_eligibility(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            desired_config_loader=loader,
            session=seeded.session,
        )
        assert role_seen == [RuntimeRole.PREVIEW]  # trigger 面板缺省 PREVIEW 不变
        assert rows_trigger[0].current_binding is not None
        assert rows_trigger[0].current_binding.id == tri.id


# ─────── 3. 两步授权 (preview → confirm) scope 基因 ───────


class TestTwoStepScope:
    def test_preview_writes_scope_payload_and_confirm_persists_scope_row(self, seeded, in_memory_preview, monkeypatch):
        """preview payload 带 scope_type/scope_id 且无 trigger_id;confirm 落 service_api 行。"""
        # preview 内部回查 declaration 走 schema 加载链; 本用例聚焦 scope 基因,
        # 直接 monkeypatch 掉加载层 (schema/eligibility 链路由 TestEligibilityRoleDispatch 覆盖)。
        monkeypatch.setattr(
            OfflineLoginBindingService,
            "load_declaration",
            staticmethod(lambda **kw: _forward_decl()),
        )
        result = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            tool_id="tool-a",
            declaration_type="forward",
            registered_domain_value="apm.example.com",
            request_cookies={"thor": "raw-cookie-value"},
            session=seeded.session,
            runtime_role=RuntimeRole.PUBLISHED,
            **_service_api_kwargs(seeded),
        )
        payload = next(iter(in_memory_preview.store.values()))
        assert payload["scope_type"] == _SCOPE.value
        assert payload["scope_id"] == seeded.app.id
        assert "trigger_id" not in payload

        binding = OfflineLoginBindingService.confirm_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            preview_token=result["preview_token"],
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
        )
        assert binding.scope_type == _SCOPE
        assert binding.scope_id == seeded.app.id
        assert binding.status == OfflineLoginBindingStatus.ACTIVE
        assert binding.capture_source == CaptureSource.FORWARD

    def test_confirm_rejects_scope_outside_app_boundary(self, seeded, in_memory_preview):
        """scope_id != 当前 app.id 的 service_api token → PreviewNotFoundError (资源隐藏)。"""
        in_memory_preview.write(
            tenant_id=seeded.tenant_id,
            scope_type=_SCOPE.value,
            scope_id=str(uuid4()),  # 别的 app 的 id
            registered_domain="apm.example.com",
            declaration={"source": "x-login-forward", "user_token_in": "cookie", "user_token_name": "thor"},
            items=[{"kind": "cookie", "name": "thor", "value": "v", "expires_at": int(time.time()) + 3600}],
            item_expires_at=int(time.time()) + 3600,
            capture_source="forward",
        )
        token = next(t for (_, t) in in_memory_preview.store)
        with pytest.raises(PreviewNotFoundError):
            OfflineLoginBindingService.confirm_capture(
                tenant_id=seeded.tenant_id,
                app=seeded.app,
                account=seeded.account,
                preview_token=token,
                user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                custom_days=None,
                session=seeded.session,
            )

    def test_legacy_trigger_token_still_persists_trigger_row(self, seeded, in_memory_preview):
        """M1 前旧形态 token (仅 trigger_id 键) confirm 仍落 trigger 行 — 向后兼容。"""
        in_memory_preview.write(
            tenant_id=seeded.tenant_id,
            trigger_id=seeded.trigger.id,
            registered_domain="apm.example.com",
            declaration={"source": "x-login-forward", "user_token_in": "cookie", "user_token_name": "thor"},
            items=[{"kind": "cookie", "name": "thor", "value": "v", "expires_at": int(time.time()) + 3600}],
            item_expires_at=int(time.time()) + 3600,
            capture_source="forward",
        )
        token = next(t for (_, t) in in_memory_preview.store)
        binding = OfflineLoginBindingService.confirm_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            preview_token=token,
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
        )
        assert binding.scope_type == OfflineLoginBindingScope.TRIGGER
        assert binding.scope_id == seeded.trigger.id


# ─────── 4. recapture tool_key 行内推导 ───────


class TestRecaptureToolKey:
    def test_tool_key_derives_from_binding_scope(self, seeded, in_memory_preview):
        """exchange recapture 的 LoginForwardContext.tool_key 由 binding.scope 行内推导。"""
        # user_token_in="cookie" — recapture 仅从 request_cookies 取自导式 ticket
        # (header 类 exchange 在单步 recapture 拿不到 header, 缺失即 MissingCookieError 被吞,
        # 这是既有语义, 本用例聚焦 tool_key 行内推导)。
        decl_exchange = LoginForwardDeclaration(
            source="x-login-exchange",
            user_token_in="cookie",
            user_token_name="thor",
            forward="all",
        )
        # 直接用 _persist 落一条 service_api exchange 行 (绕过目标站调用)。
        now = int(time.time())
        binding = OfflineLoginBindingService._persist_binding(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            registered_domain_value="apm.example.com",
            capture_source=CaptureSource.EXCHANGE,
            items=[{"kind": "cookie", "name": "thor", "value": "old", "expires_at": now + 3600}],
            item_expires_at=now + 3600,
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
            **_service_api_kwargs(seeded),
        )
        seen_ctx_keys: list[str] = []

        def fake_perform(ctx, *, sink):
            seen_ctx_keys.append(ctx.tool_key)
            sink(ctx, [{"kind": "cookie", "name": "thor", "value": "new", "expires_at": now + 7200}])
            return True

        OfflineLoginBindingService.recapture(
            tenant_id=seeded.tenant_id,
            binding=binding,
            declaration=decl_exchange,
            request_cookies={"thor": "fresh-sso-ticket"},
            exchange_url="https://apm.example.com/login/exchange",
            exchange_method="post",
            session=seeded.session,
            perform_exchange_fn=fake_perform,
        )
        assert seen_ctx_keys == [f"service_api:{seeded.app.id}"]


# ─────── 5. Controller serializer 与资源隐藏 ───────


class TestControllerContract:
    def test_serializer_has_scope_keys_and_no_trigger_id(self, seeded):
        from controllers.console.app.offline_login_bindings import _serialize_binding

        binding = OfflineLoginBindingService.capture_forward(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            declaration=_forward_decl(),
            registered_domain_value="apm.example.com",
            request_cookies={"thor": "v1"},
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
            **_service_api_kwargs(seeded),
        )
        body = _serialize_binding(binding)
        assert body["scope_type"] == _SCOPE.value
        assert body["scope_id"] == seeded.app.id
        assert "trigger_id" not in body
        assert "wrapped_capture" not in body

    def test_load_binding_404_on_scope_mismatch_and_cross_app(self, seeded):
        from werkzeug.exceptions import NotFound

        from controllers.console.app.offline_login_bindings import _load_binding_or_404

        decl = _forward_decl()
        base = {
            "tenant_id": seeded.tenant_id,
            "app": seeded.app,
            "account": seeded.account,
            "declaration": decl,
            "request_cookies": {"thor": "v1"},
            "user_expires_policy": UserExpiresPolicy.FOLLOW_COOKIE,
            "custom_days": None,
            "session": seeded.session,
        }
        trigger_binding = OfflineLoginBindingService.capture_forward(
            trigger=seeded.trigger, registered_domain_value="a.example.com", **base
        )
        service_api_binding = OfflineLoginBindingService.capture_forward(
            registered_domain_value="b.example.com", **{**base, **_service_api_kwargs(seeded)}
        )
        seeded.session.flush()

        # trigger 行按 service_api 面板加载 → 404 (scope 隐藏)
        with pytest.raises(NotFound):
            _load_binding_or_404(
                seeded.session, tenant_id=seeded.tenant_id, app=seeded.app, binding_id=trigger_binding.id
            )
        # service_api 行但按**别的 app** 加载 → 404 (app 边界)
        other_app = _new_app(seeded.tenant_id)
        seeded.session.add(other_app)
        seeded.session.flush()
        with pytest.raises(NotFound):
            _load_binding_or_404(
                seeded.session, tenant_id=seeded.tenant_id, app=other_app, binding_id=service_api_binding.id
            )
        # 正路径: scope + app 全对 → 返回
        got = _load_binding_or_404(
            seeded.session, tenant_id=seeded.tenant_id, app=seeded.app, binding_id=service_api_binding.id
        )
        assert got.id == service_api_binding.id
