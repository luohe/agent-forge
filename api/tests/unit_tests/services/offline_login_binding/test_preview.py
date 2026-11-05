"""OfflineLoginBindingService ``preview_capture`` / ``confirm_capture`` 单测
(两步授权 preview → confirm 流程, 决策 4 / 决策 8 / 决策 5.5).

测试形态与既有 ``test_service``(原 test_trigger_login_binding_service)一致:
- DB 走 ``sqlite_session`` fixture (真实 SQLite schema + ORM, 不用 mock).
- SECRET_KEY autouse 注入测试常量 (KEK 需要).
- ``time.time`` 通过 monkeypatch 锁定边界可重复.
- ``perform_login_exchange`` 通过 ``perform_exchange_fn`` 注入 mock, 不真正发 HTTP.
- Preview Redis 键通过 monkeypatch ``trigger_login_capture_preview`` 模块函数替换
  为 in-memory dict, 不依赖 Redis 服务 (单测进程隔离原则).
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from configs import dify_config
from core.tools.utils import trigger_login_capture_preview
from core.tools.utils.login_forward import LoginForwardDeclaration
from models.account import Account, AccountStatus
from models.model import App
from models.offline_login_binding import (
    CaptureSource,
    OfflineLoginBinding,
    OfflineLoginBindingScope,
    UserExpiresPolicy,
)
from models.trigger import AppTrigger
from services.offline_login_binding.service import (
    MissingCookieError,
    OfflineLoginBindingService,
    PreviewNotFoundError,
)

_TEST_SECRET = "trigger-login-binding-preview-unit-test-secret"


@pytest.fixture(autouse=True)
def _provide_secret_key() -> Iterator[None]:
    original = dify_config.SECRET_KEY
    dify_config.SECRET_KEY = _TEST_SECRET
    try:
        yield
    finally:
        dify_config.SECRET_KEY = original


# ──── Preview Redis mock: 把 trigger_login_capture_preview 模块三个函数替换成
# in-memory 实现 (单测不依赖真实 redis 进程) ────


class _InMemoryPreviewStore:
    def __init__(self) -> None:
        self.store: dict[tuple[str, str], dict] = {}

    def write(
        self,
        *,
        tenant_id: str,
        registered_domain: str,
        declaration: dict,
        items: list[dict],
        item_expires_at: int,
        capture_source: str,
        trigger_id: str | None = None,
        scope_type: str | None = None,
        scope_id: str | None = None,
        binding_id: str | None = None,
    ) -> str:
        token = f"tok-{uuid4().hex[:12]}"
        payload: dict = {
            "registered_domain": registered_domain,
            "declaration": declaration,
            "items": items,
            "item_expires_at": int(item_expires_at),
            "capture_source": capture_source,
            "issued_at": int(time.time()),
        }
        # 键位与真实 store 对齐: 有值才放(trigger 路径逐字节保持泛化前形态)
        if trigger_id is not None:
            payload["trigger_id"] = trigger_id
        if scope_type is not None:
            payload["scope_type"] = scope_type
        if scope_id is not None:
            payload["scope_id"] = scope_id
        if binding_id is not None:
            payload["binding_id"] = binding_id
        self.store[(tenant_id, token)] = payload
        return token

    def read(self, *, tenant_id: str, preview_token: str) -> dict | None:
        return self.store.get((tenant_id, preview_token))

    def delete(self, *, tenant_id: str, preview_token: str) -> None:
        self.store.pop((tenant_id, preview_token), None)


@pytest.fixture
def in_memory_preview(monkeypatch):
    store = _InMemoryPreviewStore()
    monkeypatch.setattr(
        trigger_login_capture_preview,
        "write_capture_preview",
        lambda **kw: store.write(**kw),
    )
    monkeypatch.setattr(
        trigger_login_capture_preview,
        "read_capture_preview",
        lambda **kw: store.read(**kw),
    )
    monkeypatch.setattr(
        trigger_login_capture_preview,
        "delete_capture_preview",
        lambda **kw: store.delete(**kw),
    )
    return store


# ──── 工具:造 entity / declaration ────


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
        path="/login/exchange",
        method="post",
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


def _seed_provider_and_agent(seeded, *, host: str, kind: str, cookie_name: str = "thor") -> str:
    """复用 TestListEligibility 的 schema 范式, 让 preview_capture 内部的
    ``load_declaration`` / ``load_exchange_url`` 能够拉通。"""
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


def _make_loader(dify_tools):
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


@pytest.fixture
def patch_loader(monkeypatch):
    """preview_capture 内部 ``load_declaration`` 调用 ``_list_provider_declarations``,
    后者默认走 ``load_desired_config``; 在单测里把它替换为我们控制的 loader。"""

    def _apply(dify_tools):
        loader = _make_loader(dify_tools)
        monkeypatch.setattr(
            "services.offline_login_binding.service.load_desired_config",
            loader,
        )

    return _apply


# ──── preview 基础路径 ────


class TestPreviewCaptureForward:
    def test_preview_forward_returns_natural_lifetime(self, seeded, in_memory_preview, patch_loader):
        """forward + JWT cookie: preview_token 一发, natural_ttl 与 JWT exp 对齐。"""
        provider_id = _seed_provider_and_agent(seeded, host="example.com", kind="forward", cookie_name="thor")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])

        import base64
        import json as _json

        jwt_exp = int(time.time()) + 7200
        payload = base64.urlsafe_b64encode(_json.dumps({"exp": jwt_exp}).encode()).rstrip(b"=").decode()
        jwt_value = f"hhh.{payload}.sig"

        result = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="forward",
            registered_domain_value="example.com",
            request_cookies={"thor": jwt_value},
            session=seeded.session,
        )
        assert result["capture_source"] == "forward"
        assert result["registered_domain"] == "example.com"
        assert result["preview_token"].startswith("tok-")
        assert result["cookie_natural_expires_at"] == jwt_exp
        assert abs(result["cookie_natural_ttl_seconds"] - (jwt_exp - int(time.time()))) <= 2
        assert result["items_summary"] == [{"kind": "cookie", "name": "thor"}]

    def test_preview_forward_cookie_missing_raises(self, seeded, in_memory_preview, patch_loader):
        provider_id = _seed_provider_and_agent(seeded, host="example.com", kind="forward", cookie_name="thor")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])

        with pytest.raises(MissingCookieError):
            OfflineLoginBindingService.preview_capture(
                tenant_id=seeded.tenant_id,
                app=seeded.app,
                trigger=seeded.trigger,
                account=seeded.account,
                tool_id=provider_id,
                declaration_type="forward",
                registered_domain_value="example.com",
                request_cookies={"other": "no-match"},
                session=seeded.session,
            )

    def test_preview_forward_opaque_cookie_natural_ttl_is_none(self, seeded, in_memory_preview, patch_loader):
        """决策 4 P5 修订: forward + cookie 不是 JWT 也无 default_ttl_seconds
        → cookie_natural_ttl/expires_at 都是 None (不要把写库兜底 now+TTL_CAP
        暴露成自然寿命, 让前端走 forwardLifetimeUnknown 分支)。"""
        provider_id = _seed_provider_and_agent(seeded, host="example.com", kind="forward", cookie_name="thor")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])

        result = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="forward",
            registered_domain_value="example.com",
            request_cookies={"thor": "BJ.opaque-not-a-jwt"},
            session=seeded.session,
        )
        # 写库兜底仍然给 item_expires_at = now+TTL_CAP, 但对外 natural 字段必须 None
        assert result["cookie_natural_ttl_seconds"] is None
        assert result["cookie_natural_expires_at"] is None
        assert result["capture_source"] == "forward"
        assert result["preview_token"].startswith("tok-")


class TestPreviewCaptureExchange:
    def test_preview_exchange_calls_perform_login_exchange(self, seeded, in_memory_preview, patch_loader):
        """exchange 端通过 ``sink=collector`` 收 items,**sink 不写 Redis 不写 PG**。"""
        provider_id = _seed_provider_and_agent(seeded, host="api.example.com", kind="exchange")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])

        captured_items = [
            {
                "kind": "cookie",
                "name": "session_id",
                "value": "exchange-captured",
                "domain": "example.com",
                "path": "/",
                "expires_at": int(time.time()) + 3600,
            }
        ]

        def fake_perform(ctx, *, sink):
            sink(ctx, captured_items)
            return True

        result = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="exchange",
            registered_domain_value="example.com",
            request_cookies={},  # exchange cookie 类不依赖浏览器 cookie;header 类来自 request_headers
            request_headers={"Authorization": "test-sso-ticket"},
            session=seeded.session,
            perform_exchange_fn=fake_perform,
        )
        assert result["capture_source"] == "exchange"
        assert result["registered_domain"] == "example.com"
        assert result["cookie_natural_expires_at"] == int(captured_items[0]["expires_at"])
        # PG 还没写 binding — 决策 5.5 preview 不落库
        assert seeded.session.query(OfflineLoginBinding).count() == 0


class TestPreviewExchangeSessionCookieFallback:
    """缺陷修复(login-binding-single-path-exchange-ttl-floor): 单行 exchange 两步链路
    对无 Expires/Max-Age 的 session cookie 不再以 1h 定格 ——

    - preview **不兜底**: ctx 收 ``default_ttl_seconds=None``, Redis 暂存保留
      ``expires_at=0`` 原始事实, 响应 natural=None (前端据此禁用 follow_cookie);
    - confirm **按选定 policy 兜底**: follow_cookie → 1 天; custom_days=N → N 天
      (不再被 1h 截断), 对齐 bulk ``_exchange_session_fallback_ttl`` 语义。
    """

    def _preview_exchange(
        self,
        seeded,
        in_memory_preview,
        patch_loader,
        *,
        captured_items: list[dict],
        seen: dict,
    ) -> dict:
        provider_id = _seed_provider_and_agent(seeded, host="api.example.com", kind="exchange")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])

        def fake_perform(ctx, *, sink):
            seen["default_ttl_seconds"] = ctx.default_ttl_seconds
            sink(ctx, captured_items)
            return True

        return OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="exchange",
            registered_domain_value="example.com",
            request_cookies={},
            request_headers={"Authorization": "test-sso-ticket"},
            session=seeded.session,
            perform_exchange_fn=fake_perform,
        )

    @staticmethod
    def _session_cookie_item() -> dict:
        # 模拟 lifecycle None 语义下的原始捕获项: session cookie 无 Expires/Max-Age
        return {
            "kind": "cookie",
            "name": "dauth",
            "value": "exchange-captured",
            "domain": "example.com",
            "path": "/",
            "expires_at": 0,
        }

    def test_preview_session_cookie_unbacked_and_natural_none(self, seeded, in_memory_preview, patch_loader):
        seen: dict = {}
        result = self._preview_exchange(
            seeded,
            in_memory_preview,
            patch_loader,
            captured_items=[self._session_cookie_item()],
            seen=seen,
        )
        assert seen["default_ttl_seconds"] is None
        assert result["cookie_natural_ttl_seconds"] is None
        assert result["cookie_natural_expires_at"] is None
        stored = in_memory_preview.store[(seeded.tenant_id, result["preview_token"])]
        assert stored["item_expires_at"] == 0
        assert stored["items"][0]["expires_at"] == 0

    def test_preview_mixed_items_natural_from_real_expiry(self, seeded, in_memory_preview, patch_loader):
        real_expiry = int(time.time()) + 7200
        seen: dict = {}
        result = self._preview_exchange(
            seeded,
            in_memory_preview,
            patch_loader,
            captured_items=[
                self._session_cookie_item(),
                {
                    "kind": "cookie",
                    "name": "refresh",
                    "value": "r",
                    "domain": "example.com",
                    "path": "/",
                    "expires_at": real_expiry,
                },
            ],
            seen=seen,
        )
        assert result["cookie_natural_expires_at"] == real_expiry
        assert abs(result["cookie_natural_ttl_seconds"] - (real_expiry - int(time.time()))) <= 5

    def test_confirm_follow_cookie_falls_back_one_day(self, seeded, in_memory_preview, patch_loader):
        result = self._preview_exchange(
            seeded,
            in_memory_preview,
            patch_loader,
            captured_items=[self._session_cookie_item()],
            seen={},
        )
        binding = OfflineLoginBindingService.confirm_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            preview_token=result["preview_token"],
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
        )
        now = int(time.time())
        assert abs(binding.item_expires_at - (now + 86400)) <= 5
        assert abs(binding.effective_expires_at - (now + 86400)) <= 5
        from core.tools.utils.offline_login_crypto import build_aad, derive_kek, open_capture

        kek = derive_kek(seeded.tenant_id, seeded.trigger.id, "example.com", version=1)
        aad = build_aad(seeded.tenant_id, seeded.trigger.id, "example.com", version=1)
        items = open_capture(kek, binding.wrapped_capture, aad=aad)
        assert all(int(c["expires_at"]) > 0 for c in items)

    def test_confirm_custom_days_not_truncated(self, seeded, in_memory_preview, patch_loader):
        """核心缺陷回归: custom_days=30 不再被 1h 地板静默截断。"""
        result = self._preview_exchange(
            seeded,
            in_memory_preview,
            patch_loader,
            captured_items=[self._session_cookie_item()],
            seen={},
        )
        binding = OfflineLoginBindingService.confirm_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            preview_token=result["preview_token"],
            user_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=30,
            session=seeded.session,
        )
        now = int(time.time())
        assert abs(binding.item_expires_at - (now + 30 * 86400)) <= 5
        assert abs(binding.effective_expires_at - (now + 30 * 86400)) <= 5

    def test_confirm_recapture_follow_cookie_falls_back_one_day(self, seeded, in_memory_preview, patch_loader):
        """两步重捕获同路径兜底(该链路此前无单测, 本用例顺带补上); binding_id 不变。"""
        decl = LoginForwardDeclaration(
            source="x-login-exchange",
            user_token_in="header",
            user_token_name="Authorization",
            forward="all",
        )

        def fake_perform_real(ctx, *, sink):
            sink(
                ctx,
                [
                    {
                        "kind": "cookie",
                        "name": "dauth",
                        "value": "v0",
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
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            exchange_url="https://example.com/login",
            user_token="t",
            session=seeded.session,
            perform_exchange_fn=fake_perform_real,
        )
        seeded.session.flush()
        original_id = binding.id

        seen: dict = {}

        def fake_perform_session(ctx, *, sink):
            seen["default_ttl_seconds"] = ctx.default_ttl_seconds
            sink(ctx, [self._session_cookie_item()])
            return True

        result = OfflineLoginBindingService.preview_recapture(
            tenant_id=seeded.tenant_id,
            binding=binding,
            declaration=decl,
            request_cookies={},
            request_headers={"Authorization": "test-sso-ticket"},
            exchange_url="https://example.com/login",
            session=seeded.session,
            perform_exchange_fn=fake_perform_session,
        )
        assert seen["default_ttl_seconds"] is None
        assert result["cookie_natural_ttl_seconds"] is None
        assert result["binding_id"] == original_id

        updated = OfflineLoginBindingService.confirm_recapture(
            tenant_id=seeded.tenant_id,
            binding=binding,
            preview_token=result["preview_token"],
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
        )
        now = int(time.time())
        assert updated.id == original_id
        assert abs(updated.item_expires_at - (now + 86400)) <= 5
        assert abs(updated.effective_expires_at - (now + 86400)) <= 5


class TestConfirmCapture:
    def test_confirm_capture_consumes_preview_once(self, seeded, in_memory_preview, patch_loader):
        """preview → confirm 闭环: confirm 成功后 binding 落 PG, preview_token 销毁."""
        provider_id = _seed_provider_and_agent(seeded, host="example.com", kind="forward", cookie_name="thor")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])

        result = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="forward",
            registered_domain_value="example.com",
            request_cookies={"thor": "v"},
            session=seeded.session,
        )
        token = result["preview_token"]
        binding = OfflineLoginBindingService.confirm_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            preview_token=token,
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
        )
        assert binding.capture_source == CaptureSource.FORWARD
        assert binding.registered_domain == "example.com"
        # token 已消费 → store 中无该 key
        assert (seeded.tenant_id, token) not in in_memory_preview.store

        # 二次消费同一 token → PreviewNotFoundError (400)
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

    def test_confirm_capture_expired_preview_400(self, seeded, in_memory_preview, patch_loader):
        """preview_token 不存在 → PreviewNotFoundError (controller 译 400 invalid_input)."""
        with pytest.raises(PreviewNotFoundError):
            OfflineLoginBindingService.confirm_capture(
                tenant_id=seeded.tenant_id,
                app=seeded.app,
                account=seeded.account,
                preview_token="tok-not-exists",
                user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                custom_days=None,
                session=seeded.session,
            )

    def test_confirm_capture_wrong_tenant_400(self, seeded, in_memory_preview, patch_loader):
        """跨 tenant 拿 preview_token → 资源隐藏 (400, 不暴露存在性)."""
        provider_id = _seed_provider_and_agent(seeded, host="example.com", kind="forward", cookie_name="thor")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])

        result = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="forward",
            registered_domain_value="example.com",
            request_cookies={"thor": "v"},
            session=seeded.session,
        )
        token = result["preview_token"]
        other_tenant = str(uuid4())
        with pytest.raises(PreviewNotFoundError):
            OfflineLoginBindingService.confirm_capture(
                tenant_id=other_tenant,
                app=seeded.app,
                account=seeded.account,
                preview_token=token,
                user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                custom_days=None,
                session=seeded.session,
            )

    def test_capture_idempotent_via_persist_binding_unique_constraint(self, seeded, in_memory_preview, patch_loader):
        """同 (trigger, domain) 二次 capture (决策 7 唯一索引兜底):

        - preview → confirm 第一次成功 (落 active binding);
        - 二次同 (trigger, domain) 再 preview → confirm 时 ``_persist_binding`` 把
          active-binding 冲突抛 ``BindingConflictError`` (409) — 与首次 capture 行为完全等价.
        """
        from services.offline_login_binding.service import BindingConflictError

        provider_id = _seed_provider_and_agent(seeded, host="example.com", kind="forward", cookie_name="thor")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])

        # 第 1 次 preview + confirm
        first = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="forward",
            registered_domain_value="example.com",
            request_cookies={"thor": "v1"},
            session=seeded.session,
        )
        OfflineLoginBindingService.confirm_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            preview_token=first["preview_token"],
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
        )

        # 第 2 次 preview + confirm → 冲突 409
        second = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="forward",
            registered_domain_value="example.com",
            request_cookies={"thor": "v2"},
            session=seeded.session,
        )
        with pytest.raises(BindingConflictError):
            OfflineLoginBindingService.confirm_capture(
                tenant_id=seeded.tenant_id,
                app=seeded.app,
                account=seeded.account,
                preview_token=second["preview_token"],
                user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
                custom_days=None,
                session=seeded.session,
            )


class TestWasCappedCalculation:
    """``_compute_was_capped`` 三档策略 (决策 4 UX 透明化, P5 起下线 max_cap):

    - follow_cookie → 永远 False (用户没主动收口)
    - custom_days → ``effective < created_at + custom_days * 86400``
    """

    def _make_binding(
        self,
        seeded,
        in_memory_preview,
        patch_loader,
        *,
        policy: UserExpiresPolicy,
        custom_days: int | None = None,
        jwt_exp_offset: int = 7200,
    ) -> OfflineLoginBinding:
        provider_id = _seed_provider_and_agent(seeded, host="example.com", kind="forward", cookie_name="thor")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])

        import base64
        import json as _json

        jwt_exp = int(time.time()) + jwt_exp_offset
        payload = base64.urlsafe_b64encode(_json.dumps({"exp": jwt_exp}).encode()).rstrip(b"=").decode()
        jwt_value = f"hhh.{payload}.sig"

        result = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="forward",
            registered_domain_value=f"example-{uuid4().hex[:6]}.com",  # 避免跨用例域冲突
            request_cookies={"thor": jwt_value},
            session=seeded.session,
        )
        return OfflineLoginBindingService.confirm_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            preview_token=result["preview_token"],
            user_expires_policy=policy,
            custom_days=custom_days,
            session=seeded.session,
        )

    def test_follow_cookie_never_capped(self, seeded, in_memory_preview, patch_loader):
        from controllers.console.app.trigger_login_bindings import _compute_was_capped

        binding = self._make_binding(
            seeded,
            in_memory_preview,
            patch_loader,
            policy=UserExpiresPolicy.FOLLOW_COOKIE,
        )
        assert _compute_was_capped(binding) is False

    def test_custom_days_capped_by_item(self, seeded, in_memory_preview, patch_loader):
        """custom_days=90 但 cookie 仅 2 小时 → was_capped=True (effective < user_requested)."""
        from controllers.console.app.trigger_login_bindings import _compute_was_capped

        binding = self._make_binding(
            seeded,
            in_memory_preview,
            patch_loader,
            policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=90,
            jwt_exp_offset=7200,  # 2 小时
        )
        assert _compute_was_capped(binding) is True

    def test_custom_days_not_capped_when_shorter(self, seeded, in_memory_preview, patch_loader):
        """custom_days=1 但 cookie 30 天 → was_capped=False (effective == user_requested)."""
        from controllers.console.app.trigger_login_bindings import _compute_was_capped

        binding = self._make_binding(
            seeded,
            in_memory_preview,
            patch_loader,
            policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=1,
            jwt_exp_offset=30 * 86400,
        )
        assert _compute_was_capped(binding) is False


class TestPreviewCookieNaturalLifetimeNoneBranches:
    """决策 4 P5 修订: ``preview_cookie_natural_lifetime`` 拿不到 JWT 也无 default
    → 返回 None (与写库路径解耦) — 不再走 old 兜底 3600。"""

    def test_returns_none_when_no_jwt_no_default(self):
        from services.offline_login_binding.service import (
            OfflineLoginBindingService,
        )

        out = OfflineLoginBindingService.preview_cookie_natural_lifetime(
            cookies={"thor": "not-a-jwt"},
            cookie_name="thor",
            default_ttl_seconds=0,
        )
        assert out is None

    def test_returns_none_when_cookie_absent(self):
        from services.offline_login_binding.service import (
            OfflineLoginBindingService,
        )

        out = OfflineLoginBindingService.preview_cookie_natural_lifetime(
            cookies={}, cookie_name="thor", default_ttl_seconds=0
        )
        assert out is None

    def test_returns_exp_when_jwt(self):
        import base64
        import json as _json

        from services.offline_login_binding.service import (
            OfflineLoginBindingService,
        )

        exp = int(time.time()) + 7200
        payload = base64.urlsafe_b64encode(_json.dumps({"exp": exp}).encode()).rstrip(b"=").decode()
        jwt_value = f"hhh.{payload}.sig"
        out = OfflineLoginBindingService.preview_cookie_natural_lifetime(
            cookies={"thor": jwt_value}, cookie_name="thor", default_ttl_seconds=0
        )
        assert out is not None
        assert out["expires_at"] == exp

    def test_returns_default_when_no_jwt_but_default(self):
        from services.offline_login_binding.service import (
            OfflineLoginBindingService,
        )

        before = int(time.time())
        out = OfflineLoginBindingService.preview_cookie_natural_lifetime(
            cookies={"thor": "not-a-jwt"},
            cookie_name="thor",
            default_ttl_seconds=600,
        )
        assert out is not None
        assert out["ttl_seconds"] == 600
        assert before + 600 <= out["expires_at"] <= int(time.time()) + 600


class TestSerializeBindingContract:
    """wire 契约 zero-change(ADR 决策 2 护栏,M1 门禁):

    scope 判别落表后,trigger 面板响应仍带原 ``trigger_id`` 字段(以 ``scope_id``
    回填),且**不**新增 ``scope_id`` / ``scope_type`` 字段(前端零改动)。
    """

    def _make_binding_row(self, seeded, in_memory_preview, patch_loader) -> OfflineLoginBinding:
        provider_id = _seed_provider_and_agent(seeded, host="example.com", kind="forward", cookie_name="thor")
        patch_loader([{"provider_type": "api", "provider_id": provider_id}])
        result = OfflineLoginBindingService.preview_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            trigger=seeded.trigger,
            account=seeded.account,
            tool_id=provider_id,
            declaration_type="forward",
            registered_domain_value=f"serialize-{uuid4().hex[:6]}.com",
            request_cookies={"thor": f"v{uuid4().hex[:6]}"},
            session=seeded.session,
        )
        return OfflineLoginBindingService.confirm_capture(
            tenant_id=seeded.tenant_id,
            app=seeded.app,
            account=seeded.account,
            preview_token=result["preview_token"],
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=None,
            session=seeded.session,
        )

    def test_trigger_row_serializes_trigger_id_from_scope_id(self, seeded, in_memory_preview, patch_loader):
        from controllers.console.app.trigger_login_bindings import _serialize_binding

        binding = self._make_binding_row(seeded, in_memory_preview, patch_loader)
        assert binding.scope_type == OfflineLoginBindingScope.TRIGGER
        assert binding.scope_id == str(seeded.trigger.id)

        payload = _serialize_binding(binding)
        assert payload["trigger_id"] == str(seeded.trigger.id) == binding.scope_id
        assert "scope_id" not in payload
        assert "scope_type" not in payload
        assert "wrapped_capture" not in payload
