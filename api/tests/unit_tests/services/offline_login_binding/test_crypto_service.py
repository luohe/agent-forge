"""``offline_login_binding.crypto_service`` 单测 (后端 TRD §6 / 决策 3 / 决策 7 / 决策 8)。

由 trigger_login_binding_crypto_service 泛化而来。锁定不变量:
1. **状态机过滤**: revoked / expired / account_inactive / 解密失败 全部走 ``skipped``,
   且不写 Redis; 一个 binding 失败不阻断其它 binding。
2. **Redis 键前缀 (决策 7)**: 写出的 ``login_state`` user 段含字面量 ``trigger:{trigger_id}``。
3. **run_binding value 形态**: 含 ``source="trigger_login_binding"`` / ``binding_ids`` /
   ``trigger_id`` / ``items_by_domain`` 字段 (与契约 §7.2 + 决策 7 R2 修订一致)。
4. **日志安全 (决策 8)**: logger 输出不出现 ``items / cookie_value / wrapped_capture /
   kek / user_token`` 关键词。
5. **PG 行 last_used_at 被刷新**, 状态机字段不被修改。

测试形态:
- DB 走真实 SQLite session (同 service 单测)。
- Redis 走 ``tests/unit_tests/conftest.py`` 的 autouse ``redis_mock`` (全局 MagicMock),
  通过 ``redis_mock.set.call_args_list`` 断言键名 / TTL。
- SECRET_KEY 由 ``_provide_secret_key`` fixture 设非空,让 KEK / LoginForwardCrypto 可派生。
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from configs import dify_config
from core.tools.utils.offline_login_crypto import build_aad, derive_kek, seal_capture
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
from models.trigger import AppTrigger
from services.offline_login_binding.crypto_service import prepare_for_run

_TEST_SECRET = "trigger-login-binding-crypto-service-unit-test-secret"


@pytest.fixture(autouse=True)
def _provide_secret_key() -> Iterator[None]:
    original = dify_config.SECRET_KEY
    dify_config.SECRET_KEY = _TEST_SECRET
    try:
        yield
    finally:
        dify_config.SECRET_KEY = original


# ─────── 工具:造实体 ───────


def _new_account(active: bool = True) -> Account:
    return Account(
        email=f"{uuid4().hex[:8]}@example.com",
        name=f"acc-{uuid4().hex[:6]}",
        status=AccountStatus.ACTIVE if active else AccountStatus.BANNED,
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


def _make_binding(
    *,
    tenant_id: str,
    app_id: str,
    scope_id: str,
    account_id: str,
    registered_domain: str,
    scope_type: OfflineLoginBindingScope = OfflineLoginBindingScope.TRIGGER,
    status: OfflineLoginBindingStatus = OfflineLoginBindingStatus.ACTIVE,
    item_expires_delta_seconds: int = 3600,
    revoked_reason: RevokedReason | None = None,
) -> OfflineLoginBinding:
    """构造一个真实 service 写入路径下产生的 binding (含加密 wrapped_capture)。"""
    now = int(time.time())
    items = [
        {
            "kind": "cookie",
            "name": "thor",
            "value": f"cookie-value-{uuid4().hex[:6]}",
            "domain": registered_domain,
            "path": "/",
            "expires_at": now + item_expires_delta_seconds,
        }
    ]
    kek = derive_kek(tenant_id, scope_id, registered_domain, version=1)
    aad = build_aad(tenant_id, scope_id, registered_domain, version=1)
    wrapped = seal_capture(kek, items, aad=aad)
    return OfflineLoginBinding(
        tenant_id=tenant_id,
        app_id=app_id,
        scope_type=scope_type,
        scope_id=scope_id,
        account_id=account_id,
        registered_domain=registered_domain,
        capture_source=CaptureSource.FORWARD,
        wrapped_capture=wrapped,
        item_expires_at=now + item_expires_delta_seconds,
        effective_expires_at=now + item_expires_delta_seconds,
        user_expires_policy=UserExpiresPolicy.FOLLOW_COOKIE,
        custom_days=None,
        status=status,
        revoked_reason=revoked_reason,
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


def _redis_set_calls(redis_mock) -> list[tuple[str, object, int | None]]:
    """提取 redis_mock.set 的所有调用 (key, value, ex)。"""
    calls = []
    for call in redis_mock.set.call_args_list:
        args, kwargs = call
        key = args[0]
        value = args[1] if len(args) > 1 else None
        ex = kwargs.get("ex")
        calls.append((str(key), value, ex))
    return calls


# ─────── prepare_for_run: happy path ───────


class TestPrepareForRunHappyPath:
    def test_single_active_binding_writes_redis(self, seeded):
        from extensions.ext_redis import redis_client as redis_mock

        binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="example.com",
        )
        seeded.session.add(binding)
        seeded.session.flush()

        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
            crypto=None,
        )
        assert result.ok is True
        assert result.active_count == 1
        assert result.skipped == []
        assert result.run_user_token is not None

        # 检查 Redis 写入 — 至少两个 set 调用:
        #   1) run_binding:{tenant}:{session}
        #   2) login_state:{tenant}:trigger:{trigger_id}:{domain}
        # 加上索引键 _login_state_idx 的一次 set (有 idx 写入)。
        sets = _redis_set_calls(redis_mock)
        keys = [k for k, _v, _e in sets]
        # 一定有 run_binding 写入
        assert any("run_binding:" in k for k in keys)
        # 一定有 login_state user 段以 "trigger:" 开头 (决策 7 子前缀)
        assert any(f":trigger:{seeded.trigger.id}:" in k for k in keys), f"no trigger login_state key in {keys}"


# ─────── prepare_for_run: 状态机过滤 ───────


class TestPrepareForRunStateFilter:
    def _seed_binding(self, seeded, **overrides) -> OfflineLoginBinding:
        kwargs = {
            "tenant_id": seeded.tenant_id,
            "app_id": seeded.app.id,
            "scope_id": seeded.trigger.id,
            "account_id": seeded.account.id,
            "registered_domain": "example.com",
        }
        kwargs.update(overrides)
        binding = _make_binding(**kwargs)
        seeded.session.add(binding)
        seeded.session.flush()
        return binding

    def test_revoked_binding_rejected(self, seeded):
        from extensions.ext_redis import redis_client as redis_mock

        self._seed_binding(
            seeded,
            status=OfflineLoginBindingStatus.REVOKED,
            revoked_reason=RevokedReason.MANUAL,
        )
        redis_mock.set.reset_mock()
        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        assert result.ok is False
        assert result.active_count == 0
        assert len(result.skipped) == 1
        assert result.skipped[0].reason == "revoked"
        # 不写 run_binding
        for k, _v, _e in _redis_set_calls(redis_mock):
            assert "run_binding:" not in k

    def test_expired_binding_rejected(self, seeded):
        from extensions.ext_redis import redis_client as redis_mock

        expired_binding = self._seed_binding(
            seeded, status=OfflineLoginBindingStatus.EXPIRED, revoked_reason=RevokedReason.CAP_FLOOR
        )
        # 标记 effective_expires_at 在过去
        expired_binding.effective_expires_at = int(time.time()) - 100
        seeded.session.add(expired_binding)
        seeded.session.flush()

        redis_mock.set.reset_mock()
        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        assert result.ok is False
        assert result.skipped[0].reason == "expired"

    def test_effective_expires_at_in_past_rejected(self, seeded):
        """active 但 effective_expires_at 已过去 → 拒绝 (决策 3 双保险判活)。"""
        from extensions.ext_redis import redis_client as redis_mock

        binding = self._seed_binding(seeded)
        binding.effective_expires_at = int(time.time()) - 50
        seeded.session.add(binding)
        seeded.session.flush()
        redis_mock.set.reset_mock()
        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        assert result.ok is False
        assert result.skipped[0].reason == "expired"

    def test_account_inactive_rejected(self, seeded):
        from extensions.ext_redis import redis_client as redis_mock

        banned = _new_account(active=False)
        seeded.session.add(banned)
        seeded.session.flush()
        binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=banned.id,
            registered_domain="example.com",
        )
        seeded.session.add(binding)
        seeded.session.flush()
        redis_mock.set.reset_mock()
        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        assert result.ok is False
        assert result.skipped[0].reason == "account_inactive"


# ─────── prepare_for_run: 多 binding 部分失效 ───────


class TestPrepareForRunMultiDomain:
    def test_two_active_one_revoked(self, seeded):
        from extensions.ext_redis import redis_client as redis_mock

        active_a = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="a.com",
        )
        active_b = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="b.com",
        )
        revoked = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="revoked.com",
            status=OfflineLoginBindingStatus.REVOKED,
            revoked_reason=RevokedReason.MANUAL,
        )
        seeded.session.add_all([active_a, active_b, revoked])
        seeded.session.flush()

        redis_mock.set.reset_mock()
        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        assert result.ok is True
        assert result.active_count == 2
        assert len(result.skipped) == 1
        assert result.skipped[0].reason == "revoked"
        # 写出两条 login_state 键(域各一)
        keys = [k for k, _v, _e in _redis_set_calls(redis_mock)]
        # 至少 a.com / b.com 都出现在 login_state key 命名空间内
        assert any(f"trigger:{seeded.trigger.id}:a.com" in k for k in keys)
        assert any(f"trigger:{seeded.trigger.id}:b.com" in k for k in keys)

    def test_multi_binding_shares_run_user_token_and_writes_run_binding_once(self, seeded):
        """决策 7 R2 修订:同一 run 内多个 active binding 共享同一个 run_user_token;
        run_binding 只在循环外统一写一次,items_by_domain 聚合所有注入域。

        背景:旧实现 per-binding 各生成一份 token + per-binding 覆盖写 run_binding,
        agent_node 拿到的 token 只能解开 last binding 的 login_state,其余 evict.token_mismatch。
        """
        from extensions.ext_redis import redis_client as redis_mock

        active_a = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="a.com",
        )
        active_b = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="b.com",
        )
        seeded.session.add_all([active_a, active_b])
        seeded.session.flush()

        redis_mock.set.reset_mock()
        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        assert result.ok is True
        assert result.active_count == 2
        assert result.run_user_token is not None

        # ── run_binding 只写一次,聚合 items_by_domain + binding_ids ──
        run_binding_calls = [call for call in redis_mock.set.call_args_list if "run_binding:" in str(call.args[0])]
        assert len(run_binding_calls) == 1, f"run_binding should be written exactly once, got {len(run_binding_calls)}"
        raw_value = run_binding_calls[0].args[1]
        parsed = json.loads(raw_value)
        assert parsed["source"] == "trigger_login_binding"
        assert parsed["user_token"] == result.run_user_token
        assert sorted(parsed["items_by_domain"].keys()) == ["a.com", "b.com"]
        assert sorted(parsed["binding_ids"]) == sorted([str(active_a.id), str(active_b.id)])
        assert parsed["trigger_id"] == seeded.trigger.id


# ─────── prepare_for_run: 命名空间隔离(决策 7)───────


class TestPrepareForRunNamespace:
    def test_login_state_key_carries_trigger_prefix(self, seeded):
        """写出的 login_state key 必须包含 ``trigger:{trigger_id}`` (决策 7 user 段前缀)。"""
        from extensions.ext_redis import redis_client as redis_mock

        binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="example.com",
        )
        seeded.session.add(binding)
        seeded.session.flush()
        redis_mock.set.reset_mock()
        prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        keys = [k for k, _v, _e in _redis_set_calls(redis_mock)]
        # 决策 7: user 段必须是字面量 ``trigger:{trigger_id}``, 与真实 user UUID 在字符串层不冲突
        trigger_keys = [k for k in keys if f"login_state:{seeded.tenant_id}:trigger:{seeded.trigger.id}:" in k]
        assert len(trigger_keys) >= 1, f"missing trigger login_state key in {keys}"
        # 不能写成 ``login_state:{tenant}:{account.id}:{domain}`` (这是 web 命名空间)
        web_keys = [k for k in keys if f"login_state:{seeded.tenant_id}:{seeded.account.id}:" in k]
        assert web_keys == []

    def test_run_binding_value_has_source_binding_trigger(self, seeded):
        """run_binding value 含 source / binding_ids / trigger_id / items_by_domain (契约 §7.2, 决策 7 R2 修订)。"""
        # 决策 7 R2 修订:同 run 共享 run_user_token,一次写 run_binding;
        # 字段从 binding_id 单值改为 binding_ids 列表,覆盖本 run 全部注入 binding。
        from extensions.ext_redis import redis_client as redis_mock

        binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="example.com",
        )
        seeded.session.add(binding)
        seeded.session.flush()
        redis_mock.set.reset_mock()
        prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        # 找到 run_binding 最后一次 set(我们 service 内部二次 SET patch 后)
        run_binding_call = None
        for call in redis_mock.set.call_args_list:
            key = str(call.args[0])
            if "run_binding:" in key:
                run_binding_call = call
        assert run_binding_call is not None, "no run_binding set call"
        raw_value = run_binding_call.args[1]
        parsed = json.loads(raw_value)
        assert parsed["source"] == "trigger_login_binding"
        assert parsed["binding_ids"] == [str(binding.id)]
        assert parsed["trigger_id"] == seeded.trigger.id
        assert "items_by_domain" in parsed
        assert "example.com" in parsed["items_by_domain"]
        # user_token 非空且随机
        assert isinstance(parsed.get("user_token"), str)
        assert len(parsed["user_token"]) > 20


# ─────── prepare_for_run: 日志安全(决策 8)───────


class TestLoggerSafety:
    SENSITIVE_TOKENS = (
        "cookie-value",  # cookie 明文 value 片段
        "wrapped_capture",
        "user_token=",
        "run_user_token=",
        " kek",
        "_kek=",
        "<items>",
        "items=[",
    )

    def test_prepare_for_run_logs_do_not_leak_secrets(self, seeded, caplog):
        binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="example.com",
        )
        seeded.session.add(binding)
        seeded.session.flush()

        with caplog.at_level(logging.DEBUG):
            prepare_for_run(
                tenant_id=seeded.tenant_id,
                scope_type=OfflineLoginBindingScope.TRIGGER,
                scope_id=seeded.trigger.id,
                session_id="sess-1",
                session=seeded.session,
            )
        # 只关心我们 service 的 logger;不动 login_forward_store 内部
        service_log_records = [
            r for r in caplog.records if r.name.startswith("services.offline_login_binding.crypto_service")
        ]
        all_text = "\n".join(r.getMessage() for r in service_log_records)
        for token in self.SENSITIVE_TOKENS:
            assert token not in all_text, f"logger leaked sensitive token: {token!r}\n=======\n{all_text}"

        # 但应至少有"injected"或"decrypt failed"等结构化打点 (证明不是空 log)
        assert any("offline_login_binding" in r.getMessage() for r in service_log_records)


# ─────── prepare_for_run: PG 行审计字段(last_used_at 刷新、状态机不动)───


class TestLastUsedAtAndStatePreservation:
    def test_last_used_at_updated(self, seeded):
        binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="example.com",
        )
        seeded.session.add(binding)
        seeded.session.flush()
        assert binding.last_used_at is None

        prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        seeded.session.expire_all()
        refreshed = seeded.session.get(OfflineLoginBinding, binding.id)
        assert refreshed.last_used_at is not None
        # 状态机不动
        assert refreshed.status == OfflineLoginBindingStatus.ACTIVE
        assert refreshed.revoked_at is None
        assert refreshed.revoked_reason is None


# ─────── scope 谓词隔离与 service_api 命名空间(ADR 决策 1/2/5, M1 门禁)───────


class TestScopeIsolationAndServiceApi:
    def test_trigger_prepare_ignores_service_api_rows(self, seeded):
        """同 app 下 service_api scope 行不得被 trigger prepare 命中(scope 谓词护栏)。"""
        from extensions.ext_redis import redis_client as redis_mock

        trigger_row = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="trigger.com",
        )
        service_api_row = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.app.id,
            account_id=seeded.account.id,
            registered_domain="service.com",
            scope_type=OfflineLoginBindingScope.SERVICE_API,
        )
        seeded.session.add_all([trigger_row, service_api_row])
        seeded.session.flush()

        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        assert result.ok is True
        assert result.active_count == 1

        keys = [k for k, _v, _e in _redis_set_calls(redis_mock)]
        assert any(":trigger.com" in k and f":trigger:{seeded.trigger.id}:" in k for k in keys)
        assert not any(":service.com" in k for k in keys)
        assert not any(":service_api:" in k for k in keys)

    def test_service_api_prepare_writes_service_api_namespace(self, seeded):
        """service_api scope 判活通过 → KEK 用行内 scope_id 解出,写 service_api 命名空间与 value。"""
        from extensions.ext_redis import redis_client as redis_mock

        svc_binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.app.id,
            account_id=seeded.account.id,
            registered_domain="service.com",
            scope_type=OfflineLoginBindingScope.SERVICE_API,
        )
        seeded.session.add(svc_binding)
        seeded.session.flush()

        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.SERVICE_API,
            scope_id=seeded.app.id,
            session_id="sess-9",
            session=seeded.session,
        )
        # 解密成功本身即证明:KEK/AAD 第二段用的是**行内** scope_id(== app.id)
        # (否则 open_capture InvalidTag 落入 skipped)— open_capture 会 InvalidTag 落入 skipped。
        assert result.ok is True
        assert result.active_count == 1

        sets = _redis_set_calls(redis_mock)
        keys = [k for k, _v, _e in sets]
        # login_state user 段 = service_api:{app_id}:{session_id}(决策 5)
        assert any(f":service_api:{seeded.app.id}:sess-9:" in k for k in keys)

        run_binding_sets = [(v) for k, v, _e in sets if "run_binding:" in k]
        assert run_binding_sets, "run_binding 键缺失"
        parsed = json.loads(run_binding_sets[0])
        assert parsed["source"] == "service_api_login_binding"
        assert parsed["app_id"] == seeded.app.id
        assert parsed["session_id"] == "sess-9"

    def test_trigger_run_binding_value_keeps_trigger_source_and_key(self, seeded):
        """跨进程带内契约:trigger 态 value 的 source / trigger_id 键逐字节不变。"""
        from extensions.ext_redis import redis_client as redis_mock

        binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="example.com",
        )
        seeded.session.add(binding)
        seeded.session.flush()

        prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        sets = _redis_set_calls(redis_mock)
        run_binding_sets = [(v) for k, v, _e in sets if "run_binding:" in k]
        assert run_binding_sets
        parsed = json.loads(run_binding_sets[0])
        assert parsed["source"] == "trigger_login_binding"
        assert parsed["trigger_id"] == seeded.trigger.id
        assert "app_id" not in parsed
        assert "session_id" not in parsed


class TestServiceApiIdempotentReuse:
    """M3 幂等短路 (TRD service-api §7): run_binding 未过期且 items_by_domain 键集合
    == 本次判活域集合 → 复用 token、仅 EXPIRE 两类键 + 刷新 last_used_at,不解 KEK。

    锁定:
    - 命中幂等 → ``PrepareResult(idempotent=True)``,``run_user_token`` 复用存储值,
      全程不调用 ``open_capture``,不重写任何 Redis 键(``set`` 调用数为 0);
      run_binding 与同命名空间 login_state 数据键/索引键都被 EXPIRE。
    - 域集合变化(新增/摘除 binding)→ 幂等未命中,回落至全量注入。
    - trigger scope 永不走幂等(不读 run_binding),保持现网语义。
    """

    def _seed_service_api_binding(self, seeded, domain: str):
        svc_binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.app.id,
            account_id=seeded.account.id,
            registered_domain=domain,
            scope_type=OfflineLoginBindingScope.SERVICE_API,
        )
        seeded.session.add(svc_binding)
        seeded.session.flush()
        return svc_binding

    def _first_prepare_and_capture(self, seeded, session_id: str = "sess-9") -> dict:
        from extensions.ext_redis import redis_client as redis_mock

        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.SERVICE_API,
            scope_id=seeded.app.id,
            session_id=session_id,
            session=seeded.session,
        )
        assert result.ok
        assert not result.idempotent
        sets = _redis_set_calls(redis_mock)
        run_binding_sets = [v for k, v, _e in sets if "run_binding:" in k]
        assert run_binding_sets, "run_binding 键缺失"
        redis_mock.reset_mock()
        return json.loads(run_binding_sets[0])

    def test_idempotent_reuse_reuses_token_without_decrypt(self, seeded, monkeypatch):
        import services.offline_login_binding.crypto_service as cs
        from core.tools.utils import login_forward_store
        from extensions.ext_redis import redis_client as redis_mock

        self._seed_service_api_binding(seeded, "service.com")
        stored = self._first_prepare_and_capture(seeded)

        # Redis 全局 mock 的 get 返回索引键内容,让 refresh_login_states 能续到数据键
        redis_mock.get.return_value = json.dumps(["service.com"]).encode()
        monkeypatch.setattr(login_forward_store, "read_run_binding", lambda _tid, _sid: stored)

        def _boom(*_a, **_k):
            raise AssertionError("幂等路径不得解 KEK")

        monkeypatch.setattr(cs, "open_capture", _boom)

        second = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.SERVICE_API,
            scope_id=seeded.app.id,
            session_id="sess-9",
            session=seeded.session,
        )
        assert second.ok
        assert second.idempotent is True
        assert second.active_count == 1
        assert second.run_user_token == stored["user_token"]

        # 不重写任何 Redis 键
        assert redis_mock.set.call_count == 0
        # run_binding + login_state 数据键/索引键都被 EXPIRE
        expire_keys = [str(call.args[0]) for call in redis_mock.expire.call_args_list]
        assert any("run_binding:" in key for key in expire_keys)
        assert any(f":service_api:{seeded.app.id}:sess-9:service.com" in key for key in expire_keys)
        assert any(
            f"login_state_idx:{seeded.tenant_id}:service_api:{seeded.app.id}:sess-9" in key for key in expire_keys
        )

    def test_idempotent_miss_when_binding_set_changed(self, seeded, monkeypatch):
        from core.tools.utils import login_forward_store
        from extensions.ext_redis import redis_client as redis_mock

        self._seed_service_api_binding(seeded, "service.com")
        stored = self._first_prepare_and_capture(seeded)

        # 同一 app 下新增第二个域 → 判活域集合(2)≠ stored 键集合(1) → 幂等未命中
        self._seed_service_api_binding(seeded, "other.com")
        monkeypatch.setattr(login_forward_store, "read_run_binding", lambda _tid, _sid: stored)

        second = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.SERVICE_API,
            scope_id=seeded.app.id,
            session_id="sess-9",
            session=seeded.session,
        )
        assert second.ok
        assert second.idempotent is False
        assert second.active_count == 2

        sets = _redis_set_calls(redis_mock)
        run_binding_sets = [v for k, v, _e in sets if "run_binding:" in k]
        assert run_binding_sets, "幂等未命中后必须全量重写 run_binding"
        parsed = json.loads(run_binding_sets[0])
        assert set(parsed["items_by_domain"].keys()) == {"service.com", "other.com"}

    def test_trigger_scope_never_takes_idempotent_path(self, seeded, monkeypatch):
        """trigger scope 不读 run_binding、永不幂等——即使 Redis 里躺着现成值也照样全量注入。"""
        from core.tools.utils import login_forward_store

        binding = _make_binding(
            tenant_id=seeded.tenant_id,
            app_id=seeded.app.id,
            scope_id=seeded.trigger.id,
            account_id=seeded.account.id,
            registered_domain="example.com",
        )
        seeded.session.add(binding)
        seeded.session.flush()

        def _boom(*_a, **_k):
            raise AssertionError("trigger 路径不得读 run_binding")

        monkeypatch.setattr(login_forward_store, "read_run_binding", _boom)

        result = prepare_for_run(
            tenant_id=seeded.tenant_id,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=seeded.trigger.id,
            session_id="sess-1",
            session=seeded.session,
        )
        assert result.ok
        assert result.idempotent is False
