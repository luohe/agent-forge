"""登录态转发出站单测。

锁定阶段 5 退出标准（TRD §5 / 安全阻塞项 B3、B4）：
- 未配置 SSRF 代理时 HTTP 登录工具出站被拒绝（B4，无直接回退）。
- 目标地址不在业务允许名单时被拒绝（B3）。
- 入站 userToken 回放到出站请求（cookie / header 两种声明）。
- 会话内发起的 cookie 被剥离，不回放。
- 302 跳转受控：逐跳复核允许名单，越界即拒绝；Set-Cookie 被捕获沉淀。
- 401 / 403 触发重试，超上限后抛出；Squid SSRF 拒绝不重试直接抛出。

依赖真实 ``httpx`` 行为的部分通过注入 ``fake client`` 隔离：monkeypatch
``ssrf_proxy.is_ssrf_proxy_configured`` 与 ``ssrf_proxy._get_ssrf_client``，
fake client 的 ``build_request``/``send`` 由测试脚本控制返回的 ``httpx.Response``。
"""

import httpx
import pytest

from core.tools.errors import ToolInvokeError, ToolSSRFError
from core.tools.utils import login_forward_outbound as ob
from core.tools.utils.login_forward import Allowlist, CaptureRule, LoginForwardContext, LoginForwardDeclaration

# 与 login_forward.target_in_allowlist 一致：https://api.example.com:443
_ALLOWED = Allowlist(hosts=["https://api.example.com:443"])


def _decl(**kw) -> LoginForwardDeclaration:
    defaults = {
        "source": "x-login-forward",
        "user_token_in": "cookie",
        "user_token_name": "sid",
    }
    return LoginForwardDeclaration(**{**defaults, **kw})


def _ctx(**kw) -> LoginForwardContext:
    return LoginForwardContext(
        **{
            "tenant_id": "t1",
            "user_id": "u1",
            "actor_type": "account",
            "session_id": "s1",
            "user_token": "rawtok",
            "declaration": _decl(),
            "allowlist": _ALLOWED,
            "tool_key": "api.example.com/tool",
            **kw,
        }
    )


def _response(status: int, headers: dict | None = None, text: str = "") -> httpx.Response:
    return httpx.Response(status, headers=headers or {}, text=text, request=httpx.Request("GET", "https://api.example.com"))


class _FakeClient:
    """可编程 client：``send`` 依次消费 ``self.outputs``；记录请求回放态。"""

    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.seen_headers = []
        self.seen_cookies = []
        self.n_sends = 0

    def build_request(self, **kwargs):
        return {"_kwargs": kwargs}

    def send(self, request, follow_redirects=True):
        self.n_sends += 1
        kwargs = request["_kwargs"]
        self.seen_headers.append(dict(kwargs.get("headers") or {}))
        self.seen_cookies.append(dict(kwargs.get("cookies") or {}))
        if self.outputs:
            item = self.outputs.pop(0)
            if isinstance(item, httpx.Response):
                return item
            if isinstance(item, Exception):
                raise item
        return _response(200, {"content-type": "application/json"}, '{"ok":1}')


@pytest.fixture
def patched(monkeypatch):
    def _p(client, configured=True):
        monkeypatch.setattr(ob.ssrf_proxy, "is_ssrf_proxy_configured", lambda: configured)
        monkeypatch.setattr(ob.ssrf_proxy, "_get_ssrf_client", lambda verify: client)

    return _p


class TestGuards:
    def test_no_proxy_rejects(self, monkeypatch, patched):
        monkeypatch.setattr(ob.ssrf_proxy, "is_ssrf_proxy_configured", lambda: False)
        with pytest.raises(ToolInvokeError, match="SSRF proxy"):
            ob.perform_login_forward_request(
                _ctx(),
                url="https://api.example.com/x",
                method="GET",
                headers={},
                params={},
                cookies={},
                body=None,
                files=[],
            )

    def test_not_in_allowlist_rejects(self, monkeypatch, patched):
        monkeypatch.setattr(ob.ssrf_proxy, "is_ssrf_proxy_configured", lambda: True)
        with pytest.raises(ToolInvokeError, match="allowlist"):
            ob.perform_login_forward_request(
                _ctx(),
                url="https://evil.example.com/x",
                method="GET",
                headers={},
                params={},
                cookies={},
                body=None,
                files=[],
            )


class TestInjection:
    def test_cookie_token_replayed_and_session_cookie_stripped(self, patched):
        client = _FakeClient([_response(200)])
        patched(client)
        ob.perform_login_forward_request(
            _ctx(user_token="tok123"),
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={"sid": "internal", "keep": "k"},
            body=None,
            files=[],
        )
        out_cookies = client.seen_cookies[0]
        # userToken 回放为 cookie（声明 user_token_in=cookie,name=sid）。
        assert out_cookies["sid"] == "tok123"
        # 会话内发起的会话 cookie 被剥离；其余保留。
        assert "keep" in out_cookies
        assert out_cookies["keep"] == "k"

    def test_header_token_replayed(self, patched):
        client = _FakeClient([_response(200)])
        patched(client)
        ctx = _ctx(declaration=_decl(user_token_in="header", user_token_name="Authorization"))
        ob.perform_login_forward_request(
            ctx,
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        assert client.seen_headers[0]["Authorization"] == "rawtok"


class TestControlledRedirect:
    def test_redirect_captures_set_cookie_then_follows_allowed(self, patched):
        redirect = _response(302, {"location": "https://api.example.com/home", "set-cookie": "auth=abc; Path=/"})
        ok = _response(200)
        client = _FakeClient([redirect, ok])
        patched(client)
        ctx = _ctx(declaration=_decl(captures=[CaptureRule(kind="set-cookie", name=None, replay=None)]))
        final = ob.perform_login_forward_request(
            ctx, url="https://api.example.com/x", method="GET", headers={}, params={}, cookies={}, body=None, files=[]
        )
        assert client.n_sends == 2
        assert final.status_code == 200
        # 跳转后沉淀的登录态在第二次请求里被回放。
        assert client.seen_cookies[1].get("auth") == "auth=abc"

    def test_redirect_leaving_allowlist_rejects(self, patched):
        redirect = _response(302, {"location": "https://evil.example.com/home"})
        client = _FakeClient([redirect])
        patched(client)
        with pytest.raises(ToolInvokeError, match="allowlist"):
            ob.perform_login_forward_request(
                _ctx(),
                url="https://api.example.com/x",
                method="GET",
                headers={},
                params={},
                cookies={},
                body=None,
                files=[],
            )


class TestRetry:
    def test_401_retries_then_succeeds(self, patched):
        client = _FakeClient([_response(401), _response(200)])
        patched(client)
        final = ob.perform_login_forward_request(
            _ctx(),
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        assert client.n_sends == 2
        assert final.status_code == 200

    def test_403_exhausts_retries_and_raises(self, patched):
        client = _FakeClient([_response(403)] * (ob.LOGIN_FORWARD_MAX_RETRIES + 1))
        patched(client)
        with pytest.raises(ToolInvokeError):
            ob.perform_login_forward_request(
                _ctx(),
                url="https://api.example.com/x",
                method="GET",
                headers={},
                params={},
                cookies={},
                body=None,
                files=[],
            )
        assert client.n_sends == ob.LOGIN_FORWARD_MAX_RETRIES + 1

    def test_squid_block_no_retry(self, patched):
        blocked = _response(403, {"server": "squid/4.15"})
        client = _FakeClient([blocked])
        patched(client)
        with pytest.raises(ToolSSRFError):
            ob.perform_login_forward_request(
                _ctx(),
                url="https://api.example.com/x",
                method="GET",
                headers={},
                params={},
                cookies={},
                body=None,
                files=[],
            )
        assert client.n_sends == 1