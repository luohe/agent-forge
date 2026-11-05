"""scope_bulk_items.build_scope_bulk_items 单测 (v3.5, 按 scope 一键授权)。

覆盖 v3.5 方向调整后的展开全部分支:

- **scope 过滤** — ``service_api`` 只回 ``scope_id=app.id`` 的行、
  ``trigger`` 只回各 trigger 的行;两类 scope 同存时互不混入。
- **策略沿用** — eligibility 行命中现存 binding → item 带 binding 的
  ``user_expires_policy / custom_days``;binding 缺失 → ``follow_cookie``。
- **空展开** — scope 下无任何 x-login-* 声明 → ``ScopeBulkItemsError``
  (controller 翻 400 ``invalid_param``)。
- **tenant 边界** — 别租户 App 的行不参与展开。

真实 SQLite schema + ORM 走 ``_list_eligibility_all_scopes`` 真实展开链
(Agent 行 + ApiToolProvider schema + desired_config_loader 注入缝),
只 stub 配置加载,不 mock 持久层。
"""

from __future__ import annotations

from time import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from models.account import Account, AccountStatus
from models.model import App
from models.offline_login_binding import (
    CaptureSource,
    OfflineLoginBinding,
    OfflineLoginBindingScope,
    UserExpiresPolicy,
)
from models.trigger import AppTrigger
from services.offline_login_binding.scope_bulk_items import (
    ScopeBulkItemsError,
    build_scope_bulk_items,
)

_SCOPE_API = OfflineLoginBindingScope.SERVICE_API
_TRIGGER = OfflineLoginBindingScope.TRIGGER

# ─────── 数据搭建(与 test_bulk_authorize.py 同形态)───────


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


def _insert_binding(
    session: Session,
    *,
    tenant_id: str,
    app_id: str,
    scope_type: OfflineLoginBindingScope,
    scope_id: str,
    registered_domain: str,
    user_expires_policy: UserExpiresPolicy,
    custom_days: int | None,
) -> None:
    now = int(time())
    session.add(
        OfflineLoginBinding(
            tenant_id=tenant_id,
            app_id=app_id,
            scope_type=scope_type,
            scope_id=scope_id,
            account_id=str(uuid4()),
            registered_domain=registered_domain,
            capture_source=CaptureSource.FORWARD,
            wrapped_capture="dGVzdCB3cmFwcGVkIGNhcHR1cmU=",  # 非敏感明文占位
            item_expires_at=now + 86400,
            effective_expires_at=now + 3600,
            user_expires_policy=user_expires_policy,
            custom_days=custom_days,
        )
    )
    session.flush()


_COOKIES = {"thor": "s3cr3t-cookie", "loki": "another-cookie"}


def _build(seeded, *, scope_type: OfflineLoginBindingScope, provider_ids: list[str]):
    return build_scope_bulk_items(
        app=seeded.app,
        tenant_id=seeded.tenant_id,
        cookies=_COOKIES,
        scope_type=scope_type,
        session=seeded.session,
        desired_config_loader=_desired_loader(provider_ids),
    )


# ─────── scope 过滤 ───────


class TestScopeFiltering:
    def test_service_api_scope_returns_only_service_api_rows(self, seeded) -> None:
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))
        seeded.session.add(_new_trigger(seeded.tenant_id, seeded.app.id))
        seeded.session.flush()

        items = _build(seeded, scope_type=_SCOPE_API, provider_ids=[provider_id])

        assert len(items) == 1
        item = items[0]
        assert item.scope_type is _SCOPE_API
        assert item.scope_id == str(seeded.app.id)
        assert item.tool_id == provider_id
        assert item.registered_domain == "alpha.io"
        assert item.declaration_type == "forward"

    def test_trigger_scope_returns_only_trigger_rows(self, seeded) -> None:
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))
        trigger = _new_trigger(seeded.tenant_id, seeded.app.id)
        seeded.session.add(trigger)
        seeded.session.flush()

        items = _build(seeded, scope_type=_TRIGGER, provider_ids=[provider_id])

        assert len(items) == 1
        item = items[0]
        assert item.scope_type is _TRIGGER
        assert item.scope_id == trigger.id
        assert item.tool_id == provider_id
        assert item.registered_domain == "alpha.io"

    def test_each_trigger_gets_own_row(self, seeded) -> None:
        """卡片级一个按钮授权所有 trigger:多 trigger 各展开一行 ( v3.5 决策 )。"""
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))
        triggers = [_new_trigger(seeded.tenant_id, seeded.app.id) for _ in range(2)]
        seeded.session.add_all(triggers)
        seeded.session.flush()

        items = _build(seeded, scope_type=_TRIGGER, provider_ids=[provider_id])

        assert {(i.scope_type, i.scope_id) for i in items} == {(_TRIGGER, t.id) for t in triggers}


# ─────── 策略沿用 / 默认 ───────


class TestPolicyFallback:
    def test_row_with_existing_binding_follows_binding_policy(self, seeded) -> None:
        """一键授权是重捕获:binding 已存在 → 沿用其 policy/custom_days,不重置。"""
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))
        _insert_binding(
            seeded.session,
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_type=_SCOPE_API,
            scope_id=str(seeded.app.id),
            registered_domain="alpha.io",
            user_expires_policy=UserExpiresPolicy.CUSTOM_DAYS,
            custom_days=30,
        )

        items = _build(seeded, scope_type=_SCOPE_API, provider_ids=[provider_id])

        assert len(items) == 1
        assert items[0].user_expires_policy is UserExpiresPolicy.CUSTOM_DAYS
        assert items[0].custom_days == 30

    def test_row_without_binding_defaults_to_follow_cookie(self, seeded) -> None:
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))

        items = _build(seeded, scope_type=_SCOPE_API, provider_ids=[provider_id])

        assert len(items) == 1
        assert items[0].user_expires_policy is UserExpiresPolicy.FOLLOW_COOKIE
        assert items[0].custom_days is None

    def test_dirty_binding_follow_cookie_with_stale_days_is_normalized(self, seeded) -> None:
        """存量脏数据 (follow_cookie + custom_days 非空, 老 PATCH/selections 时代遗留):
        沿用 policy 但归一化 custom_days=None — 否则单行死值会让整批一键授权
        400 ``invalid_policy``; ``_compute_effective_expires_at`` 对 follow_cookie
        本就忽略 custom_days, 归一化不丢语义。"""
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))
        _insert_binding(
            seeded.session,
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_type=_SCOPE_API,
            scope_id=str(seeded.app.id),
            registered_domain="alpha.io",
            user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
            custom_days=45,
        )

        items = _build(seeded, scope_type=_SCOPE_API, provider_ids=[provider_id])

        assert len(items) == 1
        assert items[0].user_expires_policy is UserExpiresPolicy.FOLLOW_COOKIE
        assert items[0].custom_days is None


# ─────── 空展开 / 边界 ───────


class TestEmptyAndBoundary:
    def test_no_declared_tools_raises(self, seeded) -> None:
        """scope 下无 x-login-* 声明 → 400 invalid_param 的 service 侧来源。"""
        with pytest.raises(ScopeBulkItemsError, match="scope=service_api"):
            _build(seeded, scope_type=_SCOPE_API, provider_ids=[])

    def test_trigger_scope_without_triggers_raises(self, seeded) -> None:
        provider_id = _seed_agent_and_provider(seeded, schema_yaml=_forward_schema("alpha.io", "thor"))

        # service_api 段有行,但 trigger 段一行都没有(无任何 AppTrigger)
        with pytest.raises(ScopeBulkItemsError, match="scope=trigger"):
            _build(seeded, scope_type=_TRIGGER, provider_ids=[provider_id])

    def test_expansion_does_not_cross_tenant(self, seeded, sqlite_session: Session) -> None:
        """别租户 App 的声明行不参与本租户展开。"""
        other_tenant = str(uuid4())
        other = SimpleNamespace(
            tenant_id=other_tenant,
            account=_new_account(),
            app=_new_app(other_tenant),
            session=sqlite_session,
        )
        sqlite_session.add_all([other.account, other.app])
        sqlite_session.flush()
        _seed_agent_and_provider(other, schema_yaml=_forward_schema("alpha.io", "thor"))

        # 本租户无任何声明 → 空展开;若串租户则会有行
        with pytest.raises(ScopeBulkItemsError):
            _build(seeded, scope_type=_SCOPE_API, provider_ids=[])
