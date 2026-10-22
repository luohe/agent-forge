"""登录态交换执行单测（``perform_login_exchange``）。

锁定 TRD §6 步骤 1 的出站契约：
- 交换请求必须带 schema 声明的静态 body（如 portal 需要 ``{"url","userType"}``）；
- 超时通过 ``request.extensions["timeout"]`` 下发（``Client.send`` 不接受 timeout 参数）；
- userToken 按 ``user_token_in`` 注入 cookie/header；
- 未配置 SSRF 代理、或交换地址非 https 时拒绝。
"""

from __future__ import annotations

import httpx
import pytest

from core.tools.errors import ToolInvokeError
from core.tools.utils import login_forward_lifecycle as lifecycle
from core.tools.utils.login_forward import (
    Allowlist,
    CaptureRule,
    LoginForwardContext,
    LoginForwardDeclaration,
)

_EXCHANGE_URL = "https://portal.example.com/account/sso"


def _ctx(*, body=None, user_token_in="cookie", user_token_name="ssa.ticket") -> LoginForwardContext:
    return LoginForwardContext(
        tenant_id="t1",
        user_id="u42",
        actor_type="account",
        session_id="s1",
        user_token="tok-123",
        exchange_declaration=LoginForwardDeclaration(
            source="x-login-exchange",
            user_token_in=user_token_in,
            user_token_name=user_token_name,
            path="/account/sso",
            method="post",
            body=body,
            captures=[CaptureRule(kind="set-cookie", name="dauth", replay={"in": "cookie", "name": "dauth"})],
        ),
        allowlist=Allowlist(hosts=["https://portal.example.com:443"]),
        exchange_url=_EXCHANGE_URL,
    )


class _RecordingClient:
    """记录 build_request 的入参，并返回一个可控的假响应。"""

    def __init__(self, response: httpx.Response):
        self.response = response
        self.calls: list[dict] = []

    def build_request(self, **kwargs) -> httpx.Request:
        self.calls.append(kwargs)
        return httpx.Request(
            method=kwargs["method"],
            url=kwargs["url"],
            headers=kwargs.get("headers"),
            json=kwargs.get("json"),
        )

    def send(self, request, **kwargs):
        return self.response


def _response(*, status_code=200, set_cookies=("dauth=abc; Path=/; Max-Age=600",)) -> httpx.Response:
    headers = [("set-cookie", c) for c in set_cookies]
    return httpx.Response(status_code, headers=headers, request=httpx.Request("POST", _EXCHANGE_URL))


@pytest.fixture(autouse=True)
def _ssrf_configured_and_persisted(monkeypatch):
    """隔离 SSRF 代理开关与持久化副作用；本文件只验证出站请求契约。"""
    monkeypatch.setattr(lifecycle.ssrf_proxy, "is_ssrf_proxy_configured", lambda: True)
    persisted: list[list[dict]] = []
    monkeypatch.setattr(lifecycle, "persist_exchange_captures", lambda ctx, items: persisted.append(items))
    return persisted


def _patch_client(monkeypatch, response) -> _RecordingClient:
    client = _RecordingClient(response)
    monkeypatch.setattr(lifecycle.ssrf_proxy, "_get_ssrf_client", lambda verify: client)
    return client


class TestExchangeRequestBody:
    def test_declared_body_is_sent_as_json(self, monkeypatch):
        client = _patch_client(monkeypatch, _response())
        ctx = _ctx(body={"url": "https://portal.example.com/app/", "userType": 1})
        assert lifecycle.perform_login_exchange(ctx) is True
        assert client.calls[0]["json"] == {"url": "https://portal.example.com/app/", "userType": 1}

    def test_no_body_declared_sends_none(self, monkeypatch):
        client = _patch_client(monkeypatch, _response())
        assert lifecycle.perform_login_exchange(_ctx()) is True
        assert client.calls[0]["json"] is None


class TestExchangeTimeout:
    def test_timeout_passed_via_request_extensions(self, monkeypatch):
        """``Client.send`` 不接受 timeout；必须在 build_request 的 extensions 里下发。"""
        client = _patch_client(monkeypatch, _response())
        lifecycle.perform_login_exchange(_ctx())
        timeout = client.calls[0]["extensions"]["timeout"]
        assert {"connect", "read", "write", "pool"} <= set(timeout)

    def test_send_does_not_receive_timeout_kwarg(self, monkeypatch):
        """回归：曾把 ``timeout=30`` 传给 ``send()``，在真实 httpx 上会 TypeError。"""
        sent: list[dict] = []

        class _Client(_RecordingClient):
            def send(self, request, **kwargs):
                sent.append(kwargs)
                return self.response

        client = _Client(_response())
        monkeypatch.setattr(lifecycle.ssrf_proxy, "_get_ssrf_client", lambda verify: client)
        lifecycle.perform_login_exchange(_ctx())
        assert "timeout" not in sent[0]


class TestExchangeUserTokenInjection:
    def test_token_injected_as_cookie(self, monkeypatch):
        client = _patch_client(monkeypatch, _response())
        lifecycle.perform_login_exchange(_ctx(user_token_in="cookie", user_token_name="ssa.ticket"))
        assert client.calls[0]["cookies"] == {"ssa.ticket": "tok-123"}

    def test_token_injected_as_header(self, monkeypatch):
        client = _patch_client(monkeypatch, _response())
        lifecycle.perform_login_exchange(_ctx(user_token_in="header", user_token_name="Authorization"))
        assert client.calls[0]["headers"] == {"Authorization": "tok-123"}


class TestExchangeGuards:
    def test_requires_ssrf_proxy(self, monkeypatch):
        monkeypatch.setattr(lifecycle.ssrf_proxy, "is_ssrf_proxy_configured", lambda: False)
        with pytest.raises(ToolInvokeError):
            lifecycle.perform_login_exchange(_ctx())

    def test_rejects_non_https_exchange_url(self):
        ctx = _ctx()
        ctx.exchange_url = "http://portal.example.com/account/sso"
        with pytest.raises(ToolInvokeError):
            lifecycle.perform_login_exchange(ctx)

    def test_rejects_empty_exchange_url(self):
        ctx = _ctx()
        ctx.exchange_url = ""
        with pytest.raises(ToolInvokeError):
            lifecycle.perform_login_exchange(ctx)
