"""登录态交换 sink 拆分单测(决策 5.5 / 后端 TRD §4.3 / 任务 B3)。

锁定 ``perform_login_exchange(ctx, sink=...)`` 的两条不变量:

1. **缺省 sink 行为完全等价于 main 分支**: 不传 ``sink`` 时,模块内 ``persist_exchange_captures``
   被调,Redis ``login_state`` 走既有写路径(``write_login_state`` / ``delete_login_state`` /
   ``_audit``)。monkeypatch 拦截 ``write_login_state`` 验证写入次数。
2. **自定义 sink 接管写盘**: 传 ``sink=lambda ctx, items: captured.append(items)`` 时,
   sink 被调一次性,Redis ``login_state`` **零写**(``write_login_state`` / ``delete_login_state``
   都没被调)。
"""

from __future__ import annotations

import time
from collections.abc import Iterator

import httpx
import pytest

from configs import dify_config
from core.tools.utils import login_forward_lifecycle as lifecycle
from core.tools.utils.login_forward import (
    Allowlist,
    CaptureRule,
    LoginForwardContext,
    LoginForwardDeclaration,
)

_EXCHANGE_URL = "https://portal.example.com/account/sso"
_TEST_SECRET = "trigger-login-binding-lifecycle-test-secret"


@pytest.fixture(autouse=True)
def _provide_secret_key() -> Iterator[None]:
    """``tests/unit_tests/conftest.py`` 默认置空 SECRET_KEY;本文件需要非空值以派生 KEK。"""
    original = dify_config.SECRET_KEY
    dify_config.SECRET_KEY = _TEST_SECRET
    try:
        yield
    finally:
        dify_config.SECRET_KEY = original


def _ctx() -> LoginForwardContext:
    return LoginForwardContext(
        tenant_id="t1",
        user_id="u42",
        actor_type="account",
        session_id="s1",
        user_token="tok-123",
        exchange_declaration=LoginForwardDeclaration(
            source="x-login-exchange",
            user_token_in="cookie",
            user_token_name="ssa.ticket",
            path="/account/sso",
            method="post",
            body=None,
            captures=[CaptureRule(kind="set-cookie", name="dauth", replay={"in": "cookie", "name": "dauth"})],
        ),
        allowlist=Allowlist(hosts=["https://portal.example.com:443"]),
        exchange_url=_EXCHANGE_URL,
    )


class _RecordingClient:
    def __init__(self, response: httpx.Response):
        self.response = response

    def build_request(self, **kwargs) -> httpx.Request:
        return httpx.Request(
            method=kwargs["method"],
            url=kwargs["url"],
            headers=kwargs.get("headers"),
            json=kwargs.get("json"),
        )

    def send(self, request, **kwargs):
        return self.response


def _response() -> httpx.Response:
    return httpx.Response(
        200,
        headers=[("set-cookie", "dauth=abc; Path=/; Max-Age=600")],
        request=httpx.Request("POST", _EXCHANGE_URL),
    )


@pytest.fixture(autouse=True)
def _ssrf_and_client(monkeypatch):
    monkeypatch.setattr(lifecycle.ssrf_proxy, "is_ssrf_proxy_configured", lambda: True)
    monkeypatch.setattr(lifecycle.ssrf_proxy, "_get_ssrf_client", lambda verify: _RecordingClient(_response()))


class TestDefaultSinkUnchanged:
    """缺省 sink = ``lifecycle.persist_exchange_captures``,Redis ``login_state`` 走既有写路径。"""

    def test_default_sink_writes_login_state_via_write_login_state(self, monkeypatch):
        """缺省调用触发 ``write_login_state`` ≥ 1 次(monkeypatch 拦截,验证 sink 链路)。"""
        write_calls: list[dict] = []
        monkeypatch.setattr(
            lifecycle,
            "write_login_state",
            lambda tenant_id, user_id, registered_domain, blob, ttl_seconds: write_calls.append(
                {
                    "tenant_id": tenant_id,
                    "user_id": user_id,
                    "registered_domain": registered_domain,
                    "ttl_seconds": ttl_seconds,
                }
            ),
        )
        assert lifecycle.perform_login_exchange(_ctx()) is True
        assert len(write_calls) == 1
        assert write_calls[0]["registered_domain"] == "example.com"
        assert write_calls[0]["tenant_id"] == "t1"
        assert write_calls[0]["user_id"] == "u42"

    def test_default_sink_calls_persist_exchange_captures_module_attribute(self, monkeypatch):
        """缺省 monkeypatch 拦截 ``lifecycle.persist_exchange_captures`` 仍然生效
        (与 ``test_login_forward_exchange.py`` 既有用例同套断言,保证 sink 拆分
        不破坏既有调用约定 — sink 必须通过模块属性查找)。"""
        captured: list[list[dict]] = []
        monkeypatch.setattr(lifecycle, "persist_exchange_captures", lambda ctx, items: captured.append(items))
        assert lifecycle.perform_login_exchange(_ctx()) is True
        assert len(captured) == 1
        assert captured[0][0]["name"] == "dauth"


class TestCustomSink:
    """自定义 sink 接管写盘,Redis ``login_state`` 零写。"""

    def test_custom_sink_replaces_default_redis_write(self, monkeypatch):
        """自定义 sink 被调用一次;``write_login_state`` / ``delete_login_state`` 都未被调。"""
        write_calls: list = []
        delete_calls: list = []
        monkeypatch.setattr(lifecycle, "write_login_state", lambda *a, **k: write_calls.append(a))
        monkeypatch.setattr(lifecycle, "delete_login_state", lambda *a, **k: delete_calls.append(a))

        captured: list[tuple] = []

        def _custom_sink(ctx: LoginForwardContext, items: list[dict]) -> None:
            captured.append((ctx, items))

        assert lifecycle.perform_login_exchange(_ctx(), sink=_custom_sink) is True
        assert len(captured) == 1
        ctx_arg, items_arg = captured[0]
        assert ctx_arg.tenant_id == "t1"
        assert len(items_arg) == 1
        assert items_arg[0]["name"] == "dauth"
        # Redis ``login_state`` 零写零删
        assert write_calls == []
        assert delete_calls == []

    def test_custom_sink_receives_items_after_parse(self, monkeypatch):
        """sink 在 captures 解析之后调用:items 已有 ``expires_at`` / ``domain`` 等扩展字段。"""
        monkeypatch.setattr(lifecycle, "write_login_state", lambda *a, **k: None)

        captured: list[list[dict]] = []
        assert lifecycle.perform_login_exchange(_ctx(), sink=lambda ctx, items: captured.append(items)) is True
        assert len(captured) == 1
        item = captured[0][0]
        assert "expires_at" in item
        assert "domain" in item or "source_host" in item


class TestComputeCapturesPureFunction:
    """``compute_captures`` 必须是纯函数:不写 Redis、返回结构稳定。"""

    def test_returns_buckets_structure(self, monkeypatch):
        monkeypatch.setattr(lifecycle, "write_login_state", lambda *a, **k: None)
        monkeypatch.setattr(lifecycle, "read_login_state", lambda *a, **k: None)

        items = [
            {
                "kind": "cookie",
                "name": "thor",
                "value": "v",
                "domain": "portal.example.com",
                "path": "/",
                "expires_at": 9_999_999_999,
                "secure": True,
                "http_only": True,
            },
        ]
        result = lifecycle.compute_captures(_ctx(), items)
        assert "example.com" in result.buckets
        bucket = result.buckets["example.com"]
        assert bucket.registered_domain == "example.com"
        assert "user_token_digest" in bucket.state
        assert bucket.cookies_count == 1
        assert bucket.ttl > 0
        assert result.deleted == []

    def test_empty_items_returns_empty(self):
        result = lifecycle.compute_captures(_ctx(), [])
        assert result.buckets == {}
        assert result.deleted == []

    def test_expired_items_go_to_deleted(self, monkeypatch):
        monkeypatch.setattr(lifecycle, "read_login_state", lambda *a, **k: None)
        monkeypatch.setattr(lifecycle, "write_login_state", lambda *a, **k: None)
        monkeypatch.setattr(lifecycle, "delete_login_state", lambda *a, **k: None)

        items = [
            {
                "kind": "cookie",
                "name": "old",
                "value": "v",
                "domain": "example.com",
                "path": "/",
                "expires_at": 1,  # 已过 epoch
            },
        ]
        result = lifecycle.compute_captures(_ctx(), items)
        assert result.buckets == {}
        assert "example.com" in result.deleted


class TestParseCapturesSessionCookieTtlSemantics:
    """``_parse_captures`` 对无 Max-Age/Expires 的 session cookie 的三态 TTL 语义:

    - ``default_ttl_seconds=None``(单行两步 preview 专用): **不兜底**, 保留
      ``expires_at=0`` 原始事实, 由 service confirm 按用户 policy 兜底;
    - ``default_ttl_seconds=0``(历史缺省, 运行时 replay 链路): 兜 ``_EXCHANGE_DEFAULT_TTL_SECONDS``(1h);
    - ``default_ttl_seconds=N>0``: 兜 ``now + N``;
    - 任何模式下真实 Max-Age/Expires 恒优先(优先级 1 不变)。
    """

    @staticmethod
    def _response_with_session_cookie() -> httpx.Response:
        return httpx.Response(
            200,
            headers=[("set-cookie", "dauth=abc; Path=/")],
            request=httpx.Request("POST", "https://portal.example.com/account/sso"),
        )

    def test_none_ttl_keeps_session_cookie_unbacked(self):
        items = lifecycle._parse_captures(
            self._response_with_session_cookie(),
            source_host="portal.example.com",
            captures=None,
            default_ttl_seconds=None,
        )
        assert len(items) == 1
        assert items[0]["name"] == "dauth"
        assert items[0]["expires_at"] == 0

    def test_zero_ttl_falls_back_to_exchange_default(self):
        now_before = int(time.time())
        items = lifecycle._parse_captures(
            self._response_with_session_cookie(),
            source_host="portal.example.com",
            captures=None,
            default_ttl_seconds=0,
        )
        assert len(items) == 1
        assert abs(items[0]["expires_at"] - (now_before + lifecycle._EXCHANGE_DEFAULT_TTL_SECONDS)) <= 2

    def test_positive_ttl_falls_back_to_given_value(self):
        now_before = int(time.time())
        items = lifecycle._parse_captures(
            self._response_with_session_cookie(),
            source_host="portal.example.com",
            captures=None,
            default_ttl_seconds=86400,
        )
        assert len(items) == 1
        assert abs(items[0]["expires_at"] - (now_before + 86400)) <= 2

    def test_real_max_age_wins_in_none_mode(self):
        response = httpx.Response(
            200,
            headers=[("set-cookie", "dauth=abc; Path=/; Max-Age=600")],
            request=httpx.Request("POST", "https://portal.example.com/account/sso"),
        )
        now_before = int(time.time())
        items = lifecycle._parse_captures(
            response,
            source_host="portal.example.com",
            captures=None,
            default_ttl_seconds=None,
        )
        assert len(items) == 1
        assert abs(items[0]["expires_at"] - (now_before + 600)) <= 2
