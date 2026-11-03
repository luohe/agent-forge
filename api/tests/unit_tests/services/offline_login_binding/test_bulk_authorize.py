"""OfflineLoginBindingService.bulk_authorize 单测 (v2, TRD §9 / 契约 §12.2)。

锁定不变量 (契约 §12.2 / ADR 决策 8):
- **items 驱动**: 仅 payload 指定的 (scope, domain, tool) 行被捕获, 行级策略
  (``user_expires_policy / custom_days``) 按 item 值持久化到 binding 行
  (行级回源, 与单行同语义);同一 (tool, domain) 跨 scope 是合法不同键。
- **前置校验** (在任何捕获与 eligibility 展开之前抛出): scope='app' →
  ``BulkItemNotEligibleError``;policy × custom_days 不一致 →
  ``BulkConfigInvalidPolicyError``;去重键重复 → ``BulkItemsDuplicateError``;
  items 为空 → ``total_rows=0`` 直接返回。
- **解析**: item 定位字段必须命中当前 eligibility 行且 declaration_type 一致,
  否则 ``BulkItemNotEligibleError`` (scope 越权 / 前端快照过期一视同仁)。
- 分流: 有行(任意 status) → 一律 recapture 原位 UPDATE (决策 2, 无短路, id 不变);
  无行 → capture_forward / capture_exchange 首次 INSERT。
- 行隔离: 单行失败 (exchange 已 flush 后抛错) 经 SAVEPOINT 回退, 不影响其他行 (决策 3)。
- 失败映射: missing_cookie / ssrf_blocked / target_rejected / target_unreachable /
  internal_error 不变。
- 审计: 单条 logger.info 含 total/succeeded/failed/duration_ms, 无任何 cookie 明文。

链路形态与同目录既有测试一致: eligibility 走**真实** schema 解析链
(Agent + ApiToolProvider + 注入 ``desired_config_loader``);
``load_declaration`` / ``load_exchange_url`` 走类级 monkeypatch (service 内部恒以
``desired_config_loader=None`` 回查真实配置加载链, 单测无该基建,
与 ``test_service_api_scope.TestTwoStepScope`` 同一习惯);``perform_login_exchange``
仅经 ``perform_exchange_fn`` 形参注入, 不 mock 模块全局。

域折叠注意: eligibility 按**注册域**去重 (决策 5.6), 子域会被 PSL 折叠 ——
故多行用例一律使用两标签独立注册域 (``alpha.io`` / ``beta.io`` / ``gamma.io``),
同族子域 (``a.example.com`` / ``b.example.com``) 会被去重成一行。
"""

from __future__ import annotations

import base64
import json
import logging
import time
from collections.abc import Iterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from configs import dify_config
from core.tools.errors import ToolInvokeError, ToolSSRFError
from core.tools.utils.login_forward import LoginForwardDeclaration
from models.account import Account, AccountStatus
from models.model import App
from models.offline_login_binding import (
    CaptureSource,
    OfflineLoginBinding,
    OfflineLoginBindingScope,
    OfflineLoginBindingStatus,
    UserExpiresPolicy,
)
from models.trigger import AppTrigger
from services.offline_login_binding.bulk_config_service import BulkConfigInvalidPolicyError
from services.offline_login_binding.service import (
    BulkAuthorizeItem,
    BulkItemNotEligibleError,
    BulkItemsDuplicateError,
    OfflineLoginBindingService,
)

_TEST_SECRET = "offline-login-bulk-unit-test-secret"
_COOKIE_VALUE = "s3cr3t-cookie-value"  # 审计断言用哨兵: 绝不能出现在任何日志


@pytest.fixture(autouse=True)
def _provide_secret_key() -> Iterator[None]:
    original = dify_config.SECRET_KEY
    dify_config.SECRET_KEY = _TEST_SECRET
    try:
        yield
    finally:
        dify_config.SECRET_KEY = original


# ─────── 数据搭建 ───────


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


def _forward_schema(host: str, cookie_name: str) -> str:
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


def _exchange_schema(host: str, token_name: str) -> str:
    return f"""
openapi: 3.0.0
info: {{ title: t, version: '1' }}
servers:
  - url: https://{host}
paths:
  /login:
    post:
      x-login-exchange:
        userToken: {{ in: cookie, name: {token_name} }}
        capture:
          - {{ type: set-cookie, name: sid, replay: {{ in: cookie, name: sid }} }}
"""


@pytest.fixture
def seeded(sqlite_session: Session):
    tenant_id = str(uuid4())
    account = _new_account()
    app = _new_app(tenant_id)
    sqlite_session.add_all([account, app])
    sqlite_session.flush()
    return SimpleNamespace(tenant_id=tenant_id, account=account, app=app, session=sqlite_session)


def _seed_agent_and_provider(seeded, *, schema_yaml: str) -> str:
    """真实 eligibility 链: Agent 行 + ApiToolProvider schema 行, 返回 provider_id。"""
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
        schema=schema_yaml,
        schema_type_str="openapi",
        description="",
        tools_str="[]",
        credentials_str="{}",
        custom_disclaimer="",
    )
    seeded.session.add_all([agent, provider])
    seeded.session.flush()
    return provider.id


def _desired_loader(provider_ids: list[str]):
    from services.agent_runtime_resolver import DesiredAgentConfig

    def _loader(session, *, tenant_id, agent, runtime_role):
        return DesiredAgentConfig(
            source_kind="draft",
            source_id="x",
            version="1",
            config={},
            config_dict={
                "tools": {
                    "dify_tools": [
                        {"provider_type": "api", "provider_id": pid, "tool_name": f"tool-{idx}"}
                        for idx, pid in enumerate(provider_ids)
                    ]
                }
            },
            transitional=True,
        )

    return _loader


def _patched_declarations(
    monkeypatch, declarations: dict[str, LoginForwardDeclaration], exchange_urls: dict[str, str]
) -> None:
    """类级 monkeypatch: ``load_declaration`` 按 (tool_id, declaration_type) 返回声明。

    service 内部以 ``desired_config_loader=None`` 回查真实配置加载链; 单测无该基建,
    与 ``test_service_api_scope.TestTwoStepScope`` 同一习惯做形参级替身。
    """

    def _fake_load_declaration(*, tenant_id, app, trigger=None, tool_id, declaration_type, runtime_role=None, session):
        want = "x-login-forward" if declaration_type == "forward" else "x-login-exchange"
        decl = declarations.get(tool_id)
        return decl if decl is not None and decl.source == want else None

    def _fake_load_exchange_url(*, tenant_id, app, trigger=None, tool_id, runtime_role=None, session):
        return exchange_urls.get(tool_id, "")

    monkeypatch.setattr(OfflineLoginBindingService, "load_declaration", staticmethod(_fake_load_declaration))
    monkeypatch.setattr(OfflineLoginBindingService, "load_exchange_url", staticmethod(_fake_load_exchange_url))


def _forward_decl(cookie_name: str) -> LoginForwardDeclaration:
    return LoginForwardDeclaration(
        source="x-login-forward",
        user_token_in="cookie",
        user_token_name=cookie_name,
        forward="all",
    )


def _exchange_decl(token_name: str) -> LoginForwardDeclaration:
    return LoginForwardDeclaration(
        source="x-login-exchange",
        user_token_in="cookie",
        user_token_name=token_name,
        forward="all",
    )


def _jwt_with_exp(exp: int) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode()
    return f"eyJhbGciOiJIUzI1NiJ9.{payload}.sig"


# ─────── items 构造 (契约 §12.2) ───────

_SERVICE_API = OfflineLoginBindingScope.SERVICE_API
_TRIGGER = OfflineLoginBindingScope.TRIGGER
_FOLLOW = UserExpiresPolicy.FOLLOW_COOKIE
_DAYS = UserExpiresPolicy.CUSTOM_DAYS


def _item(
    scope_type: OfflineLoginBindingScope,
    scope_id: str,
    tool_id: str,
    registered_domain: str,
    *,
    declaration_type: str = "forward",
    policy: UserExpiresPolicy = _FOLLOW,
    custom_days: int | None = None,
) -> BulkAuthorizeItem:
    return BulkAuthorizeItem(
        scope_type=scope_type,
        scope_id=scope_id,
        tool_id=tool_id,
        registered_domain=registered_domain,
        declaration_type=declaration_type,  # type: ignore[arg-type]
        user_expires_policy=policy,
        custom_days=custom_days,
    )


def _svc_item(app: App, tool_id: str, registered_domain: str, **kwargs) -> BulkAuthorizeItem:
    return _item(_SERVICE_API, str(app.id), tool_id, registered_domain, **kwargs)


def _trg_item(trigger: AppTrigger, tool_id: str, registered_domain: str, **kwargs) -> BulkAuthorizeItem:
    return _item(_TRIGGER, trigger.id, tool_id, registered_domain, **kwargs)


def _run_bulk(seeded, *, cookies: dict[str, str], items: list[BulkAuthorizeItem], loader, perform_exchange_fn=None):
    return OfflineLoginBindingService.bulk_authorize(
        app=seeded.app,
        tenant_id=seeded.tenant_id,
        account=seeded.account,
        cookies=cookies,
        items=items,
        session=seeded.session,
        desired_config_loader=loader,
        perform_exchange_fn=perform_exchange_fn,
    )


def _binding_count(session: Session, *, tenant_id: str) -> int:
    return session.execute(
        select(func.count()).select_from(OfflineLoginBinding).where(OfflineLoginBinding.tenant_id == tenant_id)
    ).scalar_one()


def _all_bindings(session: Session, *, tenant_id: str) -> list[OfflineLoginBinding]:
    return list(
        session.execute(select(OfflineLoginBinding).where(OfflineLoginBinding.tenant_id == tenant_id)).scalars()
    )


# ─────── 1. items 校验 (契约 §12.2,合适的异常在任何捕获之前抛出) ───────


class TestBulkAuthorizeItemsValidation:
    def test_empty_items_returns_zero_rows_without_expand(self, seeded):
        """items=[] → 200 语义 total_rows=0;不展开 eligibility (loader 会为 None 也安全)。"""
        result = _run_bulk(seeded, cookies={"thor": "v"}, items=[], loader=None)
        assert result.total_rows == 0
        assert result.succeeded == []
        assert result.failed == []
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 0

    def test_duplicate_key_rejected(self, seeded):
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        one = _svc_item(seeded.app, provider_id, "example.com")
        two = _svc_item(seeded.app, provider_id, "example.com", policy=_DAYS, custom_days=7)
        with pytest.raises(BulkItemsDuplicateError):
            _run_bulk(seeded, cookies={"thor": "v"}, items=[one, two], loader=None)
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 0

    @pytest.mark.parametrize("custom_days", [None, 0, 91])
    def test_custom_days_policy_inconsistency_rejected(self, seeded, custom_days: int | None):
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        bad = _svc_item(seeded.app, provider_id, "example.com", policy=_DAYS, custom_days=custom_days)
        with pytest.raises(BulkConfigInvalidPolicyError):
            _run_bulk(seeded, cookies={"thor": "v"}, items=[bad], loader=None)
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 0

    def test_follow_cookie_with_custom_days_rejected(self, seeded):
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        bad = _svc_item(seeded.app, provider_id, "example.com", policy=_FOLLOW, custom_days=7)
        with pytest.raises(BulkConfigInvalidPolicyError):
            _run_bulk(seeded, cookies={"thor": "v"}, items=[bad], loader=None)
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 0

    def test_unmatched_scope_rejected_before_any_capture(self, seeded, monkeypatch):
        """item 指向不存在的 trigger scope → 解析失败, 前排合法行也不落子。"""
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        _patched_declarations(monkeypatch, {provider_id: _forward_decl("thor")}, {})
        good = _svc_item(seeded.app, provider_id, "example.com")
        ghost = _item(_TRIGGER, str(uuid4()), provider_id, "example.com")
        with pytest.raises(BulkItemNotEligibleError):
            _run_bulk(
                seeded, cookies={"thor": _COOKIE_VALUE}, items=[good, ghost], loader=_desired_loader([provider_id])
            )
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 0

    def test_declaration_type_drift_rejected(self, seeded, monkeypatch):
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        _patched_declarations(monkeypatch, {provider_id: _forward_decl("thor")}, {})
        drift = _svc_item(seeded.app, provider_id, "example.com", declaration_type="exchange")
        with pytest.raises(BulkItemNotEligibleError):
            _run_bulk(seeded, cookies={"thor": _COOKIE_VALUE}, items=[drift], loader=_desired_loader([provider_id]))
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 0


# ─────── 2. 全成功路径 ───────


class TestBulkAuthorizeHappyPath:
    def test_forward_selected_rows_across_service_api_and_triggers(self, seeded, monkeypatch):
        """1 域 × (service_api + 2 trigger) 的 3 个 items 全成功;同 (tool, domain)
        跨 scope 是合法不同键,scope 归属正确且 cookies 不被改写。"""
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        t1 = _new_trigger(seeded.tenant_id, seeded.app.id)
        t2 = _new_trigger(seeded.tenant_id, seeded.app.id)
        seeded.session.add_all([t1, t2])
        seeded.session.flush()
        _patched_declarations(monkeypatch, {provider_id: _forward_decl("thor")}, {})

        cookies = {"thor": _COOKIE_VALUE}
        cookies_snapshot = dict(cookies)
        items = [
            _svc_item(seeded.app, provider_id, "example.com"),
            _trg_item(t1, provider_id, "example.com"),
            _trg_item(t2, provider_id, "example.com"),
        ]
        result = _run_bulk(seeded, cookies=cookies, items=items, loader=_desired_loader([provider_id]))

        assert cookies == cookies_snapshot  # cookies 只读不改
        assert result.total_rows == 3
        assert len(result.succeeded) == 3
        assert result.failed == []
        scope_types = {r.scope_type for r in result.succeeded}
        assert scope_types == {_SERVICE_API, _TRIGGER}
        assert next(r.scope_id for r in result.succeeded if r.scope_type is _SERVICE_API) == str(seeded.app.id)
        trigger_scope_ids = {r.scope_id for r in result.succeeded if r.scope_type is _TRIGGER}
        assert trigger_scope_ids == {t1.id, t2.id}
        # 每 (scope, domain) 各落一行 (ADR 决策 1: 无跨 scope 共享行)
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 3
        seeded.session.commit()  # flush-only 约定: service 无 commit, 测试代 controller 提交

    def test_unselected_eligible_rows_are_skipped(self, seeded, monkeypatch):
        """选择式语义: eligibility 有 2 行, items 只选 1 行 → 只落 1 条 binding。"""
        p1 = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))
        p2 = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("beta.io", "thor"))
        _patched_declarations(monkeypatch, {p1: _forward_decl("thor"), p2: _forward_decl("thor")}, {})

        result = _run_bulk(
            seeded,
            cookies={"thor": _COOKIE_VALUE},
            items=[_svc_item(seeded.app, p1, "alpha.io")],
            loader=_desired_loader([p1, p2]),
        )

        assert result.total_rows == 1
        assert len(result.succeeded) == 1
        assert result.succeeded[0].registered_domain == "alpha.io"
        bindings = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)
        assert [b.registered_domain for b in bindings] == ["alpha.io"]

    def test_exchange_all_success(self, seeded, monkeypatch):
        """2 个独立注册域的 exchange items 全成功;逐行调目标站;capture_source=EXCHANGE。"""
        p1 = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema("alpha.io", "session"))
        p2 = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema("beta.io", "session"))
        _patched_declarations(
            monkeypatch,
            {p1: _exchange_decl("session"), p2: _exchange_decl("session")},
            {p1: "https://alpha.io/login", p2: "https://beta.io/login"},
        )
        now = int(time.time())
        seen_urls: list[str] = []

        def fake_perform(ctx, *, sink):
            seen_urls.append(ctx.exchange_url)
            sink(ctx, [{"kind": "cookie", "name": "sid", "value": f"v{len(seen_urls)}", "expires_at": now + 7200}])
            return True

        items = [
            _svc_item(seeded.app, p1, "alpha.io", declaration_type="exchange"),
            _svc_item(seeded.app, p2, "beta.io", declaration_type="exchange"),
        ]
        result = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
            items=items,
            loader=_desired_loader([p1, p2]),
            perform_exchange_fn=fake_perform,
        )

        assert result.total_rows == 2
        assert len(result.succeeded) == 2
        assert result.failed == []
        assert seen_urls == ["https://alpha.io/login", "https://beta.io/login"]
        bindings = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)
        assert len(bindings) == 2
        assert all(b.capture_source == CaptureSource.EXCHANGE for b in bindings)
        succ_by_domain = {r.registered_domain: r for r in result.succeeded}
        for b in bindings:
            row = succ_by_domain[b.registered_domain]
            assert row.binding_id == b.id
            assert row.effective_expires_at == b.effective_expires_at > now

    def test_per_item_policies_persisted_independently(self, seeded, monkeypatch):
        """行级回源 (决策 8): 同行 payload 中各行策略独立持久化到各自 binding 行。"""
        p1 = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))
        p2 = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("beta.io", "thor"))
        _patched_declarations(monkeypatch, {p1: _forward_decl("thor"), p2: _forward_decl("thor")}, {})

        items = [
            _svc_item(seeded.app, p1, "alpha.io", policy=_FOLLOW),
            _svc_item(seeded.app, p2, "beta.io", policy=_DAYS, custom_days=45),
        ]
        result = _run_bulk(seeded, cookies={"thor": _COOKIE_VALUE}, items=items, loader=_desired_loader([p1, p2]))

        assert len(result.succeeded) == 2
        by_domain = {b.registered_domain: b for b in _all_bindings(seeded.session, tenant_id=seeded.tenant_id)}
        assert by_domain["alpha.io"].user_expires_policy == _FOLLOW
        assert by_domain["alpha.io"].custom_days is None
        assert by_domain["beta.io"].user_expires_policy == _DAYS
        assert by_domain["beta.io"].custom_days == 45


# ─────── 3. 行级失败映射 (与 v1 不变) ───────


class TestBulkAuthorizeRowFailures:
    def _seed_mixed(self, seeded, monkeypatch) -> list[str]:
        """3 行(service_api scope): ``alpha.io`` forward 可成; ``beta.io`` forward 声明
        cookie ``ghost`` 不在请求; ``gamma.io`` exchange 目标站失败。返回 provider_ids。"""
        p_ok = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))
        p_absent = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("beta.io", "ghost"))
        p_boom = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema("gamma.io", "session"))
        _patched_declarations(
            monkeypatch,
            {p_ok: _forward_decl("thor"), p_absent: _forward_decl("ghost"), p_boom: _exchange_decl("session")},
            {p_boom: "https://gamma.io/login"},
        )
        return [p_ok, p_absent, p_boom]

    def test_mixed_outcomes_aggregate_with_reason_codes(self, seeded, monkeypatch):
        p_ok, p_absent, p_boom = self._seed_mixed(seeded, monkeypatch)

        def fake_perform(ctx, *, sink):
            raise ToolInvokeError("目标站登录交换失败, 状态码: 401")

        items = [
            _svc_item(seeded.app, p_ok, "alpha.io"),
            _svc_item(seeded.app, p_absent, "beta.io"),
            _svc_item(seeded.app, p_boom, "gamma.io", declaration_type="exchange"),
        ]
        result = _run_bulk(
            seeded,
            cookies={"thor": _COOKIE_VALUE, "session": "sso-ticket"},
            items=items,
            loader=_desired_loader([p_ok, p_absent, p_boom]),
            perform_exchange_fn=fake_perform,
        )

        assert result.total_rows == 3
        assert len(result.succeeded) == 1
        assert result.succeeded[0].registered_domain == "alpha.io"
        assert len(result.failed) == 2
        by_domain = {r.registered_domain: r for r in result.failed}
        assert by_domain["beta.io"].reason_code == "missing_cookie"
        assert "ghost" in by_domain["beta.io"].message
        assert by_domain["gamma.io"].reason_code == "target_rejected"
        # 失败行不落 PG, 成功行落 PG
        bindings = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)
        assert [b.registered_domain for b in bindings] == ["alpha.io"]

    def test_tool_invoke_error_without_auth_markers_maps_target_unreachable(self, seeded, monkeypatch):
        p_boom = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema("gamma.io", "session"))
        _patched_declarations(monkeypatch, {p_boom: _exchange_decl("session")}, {p_boom: "https://gamma.io/login"})

        def fake_perform(ctx, *, sink):
            raise ToolInvokeError("connection timeout")

        result = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
            items=[_svc_item(seeded.app, p_boom, "gamma.io", declaration_type="exchange")],
            loader=_desired_loader([p_boom]),
            perform_exchange_fn=fake_perform,
        )

        assert result.total_rows == 1
        assert len(result.failed) == 1
        assert result.failed[0].reason_code == "target_unreachable"
        assert result.failed[0].message == "connection timeout"

    def test_ssrf_error_maps_to_ssrf_blocked(self, seeded, monkeypatch):
        p_boom = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema("gamma.io", "session"))
        _patched_declarations(
            monkeypatch, {p_boom: _exchange_decl("session")}, {p_boom: "http://169.254.169.254/latest"}
        )

        def fake_perform(ctx, *, sink):
            raise ToolSSRFError("blocked by ssrf proxy")

        result = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
            items=[_svc_item(seeded.app, p_boom, "gamma.io", declaration_type="exchange")],
            loader=_desired_loader([p_boom]),
            perform_exchange_fn=fake_perform,
        )

        assert len(result.failed) == 1
        assert result.failed[0].reason_code == "ssrf_blocked"
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 0

    def test_savepoint_rolls_back_partial_write_of_failed_row(self, seeded, monkeypatch):
        """sink 已 flush INSERT 后 exchange 中途报错 → 该行 SAVEPOINT 回退, 前排成功行保留。"""
        p_ok = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))
        p_boom = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema("gamma.io", "session"))
        _patched_declarations(
            monkeypatch,
            {p_ok: _forward_decl("thor"), p_boom: _exchange_decl("session")},
            {p_boom: "https://gamma.io/login"},
        )
        now = int(time.time())

        def fake_perform(ctx, *, sink):
            # 先落 INSERT 再抛错 — 模拟交换流程中途失败。
            sink(ctx, [{"kind": "cookie", "name": "sid", "value": "v", "expires_at": now + 7200}])
            raise ToolInvokeError("connection reset after capture")

        items = [
            _svc_item(seeded.app, p_ok, "alpha.io"),
            _svc_item(seeded.app, p_boom, "gamma.io", declaration_type="exchange"),
        ]
        result = _run_bulk(
            seeded,
            cookies={"thor": _COOKIE_VALUE, "session": "sso-ticket"},
            items=items,
            loader=_desired_loader([p_ok, p_boom]),
            perform_exchange_fn=fake_perform,
        )

        assert len(result.succeeded) == 1
        assert len(result.failed) == 1
        assert result.failed[0].reason_code == "target_unreachable"
        # 失败行的 INSERT 被 SAVEPOINT 回退, 成功行保留, 外层 session 仍可继续读。
        bindings = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)
        assert [b.registered_domain for b in bindings] == ["alpha.io"]


# ─────── 4. recapture 分流 (决策 2) ───────


class TestBulkAuthorizeRecapture:
    def _seed_forward_row(self, seeded, monkeypatch):
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        _patched_declarations(monkeypatch, {provider_id: _forward_decl("thor")}, {})
        return provider_id

    def test_active_row_recaptured_in_place_no_duplicate(self, seeded, monkeypatch):
        """active 行无短路: 重复提交同 item 走 recapture, id 不变、无 BindingConflictError、无重复行。"""
        provider_id = self._seed_forward_row(seeded, monkeypatch)
        recapture_calls = {"n": 0}
        real_recapture = OfflineLoginBindingService.recapture

        def _spy_recapture(**kwargs):
            recapture_calls["n"] += 1
            return real_recapture(**kwargs)

        monkeypatch.setattr(OfflineLoginBindingService, "recapture", staticmethod(_spy_recapture))
        exp = int(time.time()) + 5_000_000  # < TTL 上限(90d), follow_cookie 下 effective 即 jwt exp
        cookies = {"thor": _jwt_with_exp(exp)}
        item = _svc_item(seeded.app, provider_id, "example.com")

        first = _run_bulk(seeded, cookies=cookies, items=[item], loader=_desired_loader([provider_id]))
        assert len(first.succeeded) == 1
        binding_id = first.succeeded[0].binding_id
        assert first.succeeded[0].effective_expires_at == exp
        assert recapture_calls["n"] == 0  # 首捕获走分流 B

        second = _run_bulk(seeded, cookies=cookies, items=[item], loader=_desired_loader([provider_id]))
        assert len(second.succeeded) == 1
        assert second.failed == []
        assert second.succeeded[0].binding_id == binding_id  # 原位 UPDATE
        assert second.succeeded[0].effective_expires_at == exp
        assert recapture_calls["n"] == 1  # 一律 recapture, 无 idempotent 短路 (决策 2)
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 1

    def test_revoked_row_reactivated_by_recapture(self, seeded, monkeypatch):
        provider_id = self._seed_forward_row(seeded, monkeypatch)
        exp = int(time.time()) + 5_000_000
        cookies = {"thor": _jwt_with_exp(exp)}
        item = _svc_item(seeded.app, provider_id, "example.com")
        _run_bulk(seeded, cookies=cookies, items=[item], loader=_desired_loader([provider_id]))
        binding = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)[0]
        OfflineLoginBindingService.revoke(
            tenant_id=seeded.tenant_id, binding=binding, current_user_id=str(seeded.account.id), session=seeded.session
        )
        seeded.session.commit()
        assert binding.status == OfflineLoginBindingStatus.REVOKED

        result = _run_bulk(seeded, cookies=cookies, items=[item], loader=_desired_loader([provider_id]))

        assert len(result.succeeded) == 1
        assert result.succeeded[0].binding_id == binding.id
        assert binding.status == OfflineLoginBindingStatus.ACTIVE
        assert binding.revoked_reason is None
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 1

    def test_item_policy_change_applies_on_recapture(self, seeded, monkeypatch):
        """行级策略改为 custom_days → 下一次提交 recapture 按新 item 策略重算 effective
        (三层 min)且持久化行级策略值 (v1 的"配置侧改策略"场景的行级回源形态)。"""
        provider_id = self._seed_forward_row(seeded, monkeypatch)
        exp = int(time.time()) + 5_000_000
        cookies = {"thor": _jwt_with_exp(exp)}
        first = _run_bulk(
            seeded,
            cookies=cookies,
            items=[_svc_item(seeded.app, provider_id, "example.com")],
            loader=_desired_loader([provider_id]),
        )
        assert first.succeeded[0].effective_expires_at == exp

        before = int(time.time())
        second = _run_bulk(
            seeded,
            cookies=cookies,
            items=[_svc_item(seeded.app, provider_id, "example.com", policy=_DAYS, custom_days=10)],
            loader=_desired_loader([provider_id]),
        )
        after = int(time.time())

        assert len(second.succeeded) == 1
        effective = second.succeeded[0].effective_expires_at
        assert before + 10 * 86400 <= effective <= after + 10 * 86400
        binding = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)[0]
        assert binding.user_expires_policy == _DAYS
        assert binding.custom_days == 10


# ─────── 4.5 exchange 未知自然寿命降级 (v2.1 乐观放开 follow_cookie) ───────


class TestBulkExchangeSessionFallback:
    """bulk 不做逐行 preview, 捕获前无法预知 exchange 行的 Cookie 自然寿命;
    捕获层 ``_parse_captures`` 会把无 Expires 的 session cookie 兜底为
    ``now + ctx.default_ttl_seconds``。bulk 在 ``_capture_row_in_txn`` 接线:
    follow_cookie → 1 天兜底 (决策 10, 用户确认保守短绑定); custom_days → 用户天数兜底
    (生产缺省 0 → lifecycle 只兜 1 小时)。
    fake 按 ``ctx.default_ttl_seconds`` 回算 expires_at, 复刻捕获层降级语义。"""

    def _seed_exchange_row(self, seeded, monkeypatch, domain: str = "alpha.io"):
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema(domain, "session"))
        _patched_declarations(
            monkeypatch, {provider_id: _exchange_decl("session")}, {provider_id: f"https://{domain}/login"}
        )
        return provider_id

    def test_follow_cookie_session_cookie_floored_to_1d(self, seeded, monkeypatch):
        provider_id = self._seed_exchange_row(seeded, monkeypatch)
        now = int(time.time())
        seen_ttls: list[int] = []

        def fake_perform(ctx, *, sink):
            seen_ttls.append(ctx.default_ttl_seconds)
            sink(ctx, [{"kind": "cookie", "name": "sid", "value": "v", "expires_at": now + ctx.default_ttl_seconds}])
            return True

        result = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
            items=[_svc_item(seeded.app, provider_id, "alpha.io", declaration_type="exchange")],
            loader=_desired_loader([provider_id]),
            perform_exchange_fn=fake_perform,
        )

        assert len(result.succeeded) == 1
        assert result.failed == []
        assert seen_ttls == [1 * 86400]
        assert 1 * 86400 <= result.succeeded[0].effective_expires_at - now <= 1 * 86400 + 5

    def test_custom_days_uses_user_days_as_floor(self, seeded, monkeypatch):
        """custom_days=45: 用户显式指定的天数不被 1h 地板截断, 45 天同时是捕获兜底
        与三层 min 结果。"""
        provider_id = self._seed_exchange_row(seeded, monkeypatch)
        now = int(time.time())
        seen_ttls: list[int] = []

        def fake_perform(ctx, *, sink):
            seen_ttls.append(ctx.default_ttl_seconds)
            sink(ctx, [{"kind": "cookie", "name": "sid", "value": "v", "expires_at": now + ctx.default_ttl_seconds}])
            return True

        result = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
            items=[
                _svc_item(
                    seeded.app, provider_id, "alpha.io", declaration_type="exchange", policy=_DAYS, custom_days=45
                )
            ],
            loader=_desired_loader([provider_id]),
            perform_exchange_fn=fake_perform,
        )

        assert len(result.succeeded) == 1
        assert seen_ttls == [45 * 86400]
        assert 45 * 86400 - 5 <= result.succeeded[0].effective_expires_at - now <= 45 * 86400 + 5
        binding = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)[0]
        assert binding.user_expires_policy == _DAYS
        assert binding.custom_days == 45

    def test_genuine_expires_not_capped_by_floor(self, seeded, monkeypatch):
        """目标站返回真实 Expires (捕获层优先级 1) 时, 1 天地板不缩短真实寿命。"""
        provider_id = self._seed_exchange_row(seeded, monkeypatch)
        now = int(time.time())

        def fake_perform(ctx, *, sink):
            assert ctx.default_ttl_seconds == 1 * 86400  # 接线仍在, 真实 expires_at 胜出
            sink(ctx, [{"kind": "cookie", "name": "sid", "value": "v", "expires_at": now + 7200}])
            return True

        result = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
            items=[_svc_item(seeded.app, provider_id, "alpha.io", declaration_type="exchange")],
            loader=_desired_loader([provider_id]),
            perform_exchange_fn=fake_perform,
        )

        assert len(result.succeeded) == 1
        assert result.succeeded[0].effective_expires_at == now + 7200

    def test_recapture_exchange_row_wires_fallback(self, seeded, monkeypatch):
        """分流 A: 既有 exchange 行 recapture 与首捕获 (分流 B) 同接线语义。"""
        provider_id = self._seed_exchange_row(seeded, monkeypatch)
        now = int(time.time())
        seen_ttls: list[int] = []

        def fake_perform(ctx, *, sink):
            seen_ttls.append(ctx.default_ttl_seconds)
            sink(ctx, [{"kind": "cookie", "name": "sid", "value": "v", "expires_at": now + ctx.default_ttl_seconds}])
            return True

        first = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
            items=[
                _svc_item(seeded.app, provider_id, "alpha.io", declaration_type="exchange", policy=_DAYS, custom_days=7)
            ],
            loader=_desired_loader([provider_id]),
            perform_exchange_fn=fake_perform,
        )
        assert len(first.succeeded) == 1
        binding_id = first.succeeded[0].binding_id

        second = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
            items=[_svc_item(seeded.app, provider_id, "alpha.io", declaration_type="exchange")],
            loader=_desired_loader([provider_id]),
            perform_exchange_fn=fake_perform,
        )

        assert len(second.succeeded) == 1
        assert second.succeeded[0].binding_id == binding_id  # 原位 UPDATE
        assert seen_ttls == [7 * 86400, 1 * 86400]
        assert 1 * 86400 - 5 <= second.succeeded[0].effective_expires_at - now <= 1 * 86400 + 5


# ─────── 5. 审计日志 (红线) ───────


class TestBulkAuthorizeAudit:
    def test_single_audit_log_with_metadata_only(self, seeded, monkeypatch, caplog):
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        _patched_declarations(monkeypatch, {provider_id: _forward_decl("thor")}, {})

        with caplog.at_level(logging.INFO, logger="services.offline_login_binding.service"):
            result = _run_bulk(
                seeded,
                cookies={"thor": _COOKIE_VALUE},
                items=[_svc_item(seeded.app, provider_id, "example.com")],
                loader=_desired_loader([provider_id]),
            )

        audit = [r for r in caplog.records if "bulk_authorize" in r.getMessage()]
        assert len(audit) == 1  # 单条聚合审计, 非逐行
        message = audit[0].getMessage()
        assert "total_rows=1" in message
        assert result.total_rows == 1
        assert "succeeded=1" in message
        assert "failed=0" in message
        assert "duration_ms=" in message
        # 红线: cookie 明文不出现在任何日志记录 (消息模板 + 参数渲染后)
        assert _COOKIE_VALUE not in caplog.text
        assert "sso-ticket" not in caplog.text

    def test_empty_items_still_writes_audit(self, seeded, caplog):
        """空 items 快速路径也写单条审计 (观测性与非空路径对齐)。"""
        with caplog.at_level(logging.INFO, logger="services.offline_login_binding.service"):
            result = _run_bulk(seeded, cookies={"thor": _COOKIE_VALUE}, items=[], loader=None)

        assert result.total_rows == 0
        audit = [r for r in caplog.records if "bulk_authorize" in r.getMessage()]
        assert len(audit) == 1
        assert "total_rows=0" in audit[0].getMessage()
