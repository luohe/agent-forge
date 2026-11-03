"""OfflineLoginBindingService.bulk_authorize 单测 (app-bulk-login-binding 后端 TRD §5 / §8)。

锁定不变量 (契约 §10 验证矩阵 "一键授权 service 单测" 行):
- 行展开: service_api (PUBLISHED) + 每个 AppTrigger (PREVIEW) × eligibility 域;
  ``scope='app'`` 不会出现 (ADR 决策 1)。
- 分流: 有行(任意 status) → 一律 recapture 原位 UPDATE (决策 2, 无短路, id 不变);
  无行 → capture_forward / capture_exchange 首次 INSERT。
- 行隔离: 单行失败 (exchange 已 flush 后抛错) 经 SAVEPOINT 回退, 不影响其他行 (决策 3)。
- 失败映射: missing_cookie / ssrf_blocked / target_rejected / target_unreachable /
  internal_error (决策 3);``recapture`` 内部吞咽 OfflineLoginBindingError 的单行
  语义被 bulk 侧调用前 cookie 自检抵消 (TRD 修订记录 M12)。
- 整体闸: 未配置 → ``BulkConfigMissingError``;``enabled=False`` → ``BulkDisabledError``。
- 审计: 单条 logger.info 含 total/succeeded/failed/duration_ms, 无任何 cookie 明文 (决策 8)。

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
from services.offline_login_binding.bulk_config_service import (
    AppLoginBindingBulkConfigService,
    BulkConfigMissingError,
    BulkDisabledError,
)
from services.offline_login_binding.service import OfflineLoginBindingService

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


def _set_config(seeded, *, policy: UserExpiresPolicy, custom_days: int | None = None, enabled: bool = True) -> None:
    cfg = AppLoginBindingBulkConfigService.upsert(
        tenant_id=seeded.tenant_id,
        app_id=seeded.app.id,
        default_expires_policy=policy,
        custom_days=custom_days,
        updated_by=str(uuid4()),
        session=seeded.session,
    )
    if not enabled:
        cfg.enabled = False
    seeded.session.commit()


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


def _run_bulk(seeded, *, cookies: dict[str, str], loader, perform_exchange_fn=None):
    return OfflineLoginBindingService.bulk_authorize(
        app=seeded.app,
        tenant_id=seeded.tenant_id,
        account=seeded.account,
        cookies=cookies,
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


# ─────── 1. 全成功路径 ───────


class TestBulkAuthorizeHappyPath:
    def test_forward_all_success_across_service_api_and_triggers(self, seeded, monkeypatch):
        """1 域 × (service_api + 2 trigger) = 3 行全成功;scope 归属正确且 cookies 不被改写。"""
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        t1 = _new_trigger(seeded.tenant_id, seeded.app.id)
        t2 = _new_trigger(seeded.tenant_id, seeded.app.id)
        seeded.session.add_all([t1, t2])
        seeded.session.flush()
        _set_config(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE)
        _patched_declarations(monkeypatch, {provider_id: _forward_decl("thor")}, {})

        cookies = {"thor": _COOKIE_VALUE}
        cookies_snapshot = dict(cookies)
        result = _run_bulk(seeded, cookies=cookies, loader=_desired_loader([provider_id]))

        assert cookies == cookies_snapshot  # cookies 只读不改 (决策 8)
        assert result.total_rows == 3
        assert len(result.succeeded) == 3
        assert result.failed == []
        scope_types = {r.scope_type for r in result.succeeded}
        assert scope_types == {OfflineLoginBindingScope.SERVICE_API, OfflineLoginBindingScope.TRIGGER}
        assert next(
            r.scope_id for r in result.succeeded if r.scope_type is OfflineLoginBindingScope.SERVICE_API
        ) == str(seeded.app.id)
        trigger_scope_ids = {r.scope_id for r in result.succeeded if r.scope_type is OfflineLoginBindingScope.TRIGGER}
        assert trigger_scope_ids == {t1.id, t2.id}
        # 每 (scope, domain) 各落一行 (ADR 决策 1: 无跨 scope 共享行)
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 3
        seeded.session.commit()  # flush-only 约定: service 无 commit, 测试代 controller 提交

    def test_exchange_all_success(self, seeded, monkeypatch):
        """2 个独立注册域的 exchange 行全成功;逐行调目标站;capture_source=EXCHANGE。"""
        p1 = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema("alpha.io", "session"))
        p2 = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema("beta.io", "session"))
        _set_config(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE)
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

        result = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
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


# ─────── 2. 行级失败映射 ───────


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
        provider_ids = self._seed_mixed(seeded, monkeypatch)
        _set_config(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE)

        def fake_perform(ctx, *, sink):
            raise ToolInvokeError("目标站登录交换失败, 状态码: 401")

        result = _run_bulk(
            seeded,
            cookies={"thor": _COOKIE_VALUE, "session": "sso-ticket"},
            loader=_desired_loader(provider_ids),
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
        _set_config(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE)
        _patched_declarations(monkeypatch, {p_boom: _exchange_decl("session")}, {p_boom: "https://gamma.io/login"})

        def fake_perform(ctx, *, sink):
            raise ToolInvokeError("connection timeout")

        result = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
            loader=_desired_loader([p_boom]),
            perform_exchange_fn=fake_perform,
        )

        assert result.total_rows == 1
        assert len(result.failed) == 1
        assert result.failed[0].reason_code == "target_unreachable"
        assert result.failed[0].message == "connection timeout"

    def test_ssrf_error_maps_to_ssrf_blocked(self, seeded, monkeypatch):
        p_boom = _seed_agent_and_provider(seeded, schema_yaml=_exchange_schema("gamma.io", "session"))
        _set_config(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE)
        _patched_declarations(
            monkeypatch, {p_boom: _exchange_decl("session")}, {p_boom: "http://169.254.169.254/latest"}
        )

        def fake_perform(ctx, *, sink):
            raise ToolSSRFError("blocked by ssrf proxy")

        result = _run_bulk(
            seeded,
            cookies={"session": "sso-ticket"},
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
        _set_config(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE)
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

        result = _run_bulk(
            seeded,
            cookies={"thor": _COOKIE_VALUE, "session": "sso-ticket"},
            loader=_desired_loader([p_ok, p_boom]),
            perform_exchange_fn=fake_perform,
        )

        assert len(result.succeeded) == 1
        assert len(result.failed) == 1
        assert result.failed[0].reason_code == "target_unreachable"
        # 失败行的 INSERT 被 SAVEPOINT 回退, 成功行保留, 外层 session 仍可继续读。
        bindings = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)
        assert [b.registered_domain for b in bindings] == ["alpha.io"]


# ─────── 3. recapture 分流 (决策 2) ───────


class TestBulkAuthorizeRecapture:
    def _seed_forward_row(self, seeded, monkeypatch):
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        _set_config(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE)
        _patched_declarations(monkeypatch, {provider_id: _forward_decl("thor")}, {})
        return _desired_loader([provider_id])

    def test_active_row_recaptured_in_place_no_duplicate(self, seeded, monkeypatch):
        """active 行无短路: 重复点击走 recapture, id 不变、无 BindingConflictError、无重复行。"""
        exp = int(time.time()) + 5_000_000  # < TTL 上限(90d), follow_cookie 下 effective 即 jwt exp
        loader = self._seed_forward_row(seeded, monkeypatch)
        recapture_calls = {"n": 0}
        real_recapture = OfflineLoginBindingService.recapture

        def _spy_recapture(**kwargs):
            recapture_calls["n"] += 1
            return real_recapture(**kwargs)

        monkeypatch.setattr(OfflineLoginBindingService, "recapture", staticmethod(_spy_recapture))
        cookies = {"thor": _jwt_with_exp(exp)}

        first = _run_bulk(seeded, cookies=cookies, loader=loader)
        assert len(first.succeeded) == 1
        binding_id = first.succeeded[0].binding_id
        assert first.succeeded[0].effective_expires_at == exp
        assert recapture_calls["n"] == 0  # 首捕获走分流 B

        second = _run_bulk(seeded, cookies=cookies, loader=loader)
        assert len(second.succeeded) == 1
        assert second.failed == []
        assert second.succeeded[0].binding_id == binding_id  # 原位 UPDATE
        assert second.succeeded[0].effective_expires_at == exp
        assert recapture_calls["n"] == 1  # 一律 recapture, 无 idempotent 短路 (决策 2)
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 1

    def test_revoked_row_reactivated_by_recapture(self, seeded, monkeypatch):
        exp = int(time.time()) + 5_000_000
        loader = self._seed_forward_row(seeded, monkeypatch)
        cookies = {"thor": _jwt_with_exp(exp)}
        _run_bulk(seeded, cookies=cookies, loader=loader)
        binding = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)[0]
        OfflineLoginBindingService.revoke(
            tenant_id=seeded.tenant_id, binding=binding, current_user_id=str(seeded.account.id), session=seeded.session
        )
        seeded.session.commit()
        assert binding.status == OfflineLoginBindingStatus.REVOKED

        result = _run_bulk(seeded, cookies=cookies, loader=loader)

        assert len(result.succeeded) == 1
        assert result.succeeded[0].binding_id == binding.id
        assert binding.status == OfflineLoginBindingStatus.ACTIVE
        assert binding.revoked_reason is None
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 1

    def test_config_policy_change_applies_on_recapture(self, seeded, monkeypatch):
        """配置侧改策略 → 下次点击 recapture 按新策略重算 effective (三层 min)。"""
        exp = int(time.time()) + 5_000_000
        loader = self._seed_forward_row(seeded, monkeypatch)
        cookies = {"thor": _jwt_with_exp(exp)}
        first = _run_bulk(seeded, cookies=cookies, loader=loader)
        assert first.succeeded[0].effective_expires_at == exp

        _set_config(seeded, policy=UserExpiresPolicy.CUSTOM_DAYS, custom_days=10)
        before = int(time.time())
        second = _run_bulk(seeded, cookies=cookies, loader=loader)
        after = int(time.time())

        assert len(second.succeeded) == 1
        effective = second.succeeded[0].effective_expires_at
        assert before + 10 * 86400 <= effective <= after + 10 * 86400
        binding = _all_bindings(seeded.session, tenant_id=seeded.tenant_id)[0]
        assert binding.user_expires_policy == UserExpiresPolicy.CUSTOM_DAYS
        assert binding.custom_days == 10


# ─────── 4. 整体闸 (配置缺失/禁用) ───────


class TestBulkAuthorizeConfigGate:
    def test_missing_config_raises(self, seeded):
        with pytest.raises(BulkConfigMissingError):
            _run_bulk(seeded, cookies={"thor": "v"}, loader=None)

    def test_disabled_config_raises_before_any_row_work(self, seeded):
        _set_config(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE, enabled=False)
        with pytest.raises(BulkDisabledError):
            _run_bulk(seeded, cookies={"thor": "v"}, loader=None)
        assert _binding_count(seeded.session, tenant_id=seeded.tenant_id) == 0


# ─────── 5. 审计日志 (决策 8 红线) ───────


class TestBulkAuthorizeAudit:
    def test_single_audit_log_with_metadata_only(self, seeded, monkeypatch, caplog):
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("example.com", "thor"))
        _set_config(seeded, policy=UserExpiresPolicy.FOLLOW_COOKIE)
        _patched_declarations(monkeypatch, {provider_id: _forward_decl("thor")}, {})

        with caplog.at_level(logging.INFO, logger="services.offline_login_binding.service"):
            result = _run_bulk(seeded, cookies={"thor": _COOKIE_VALUE}, loader=_desired_loader([provider_id]))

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
