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
    # 兼容旧形参 ``declaration``：按声明 source 路由到 forward_declaration /
    # exchange_declaration，使既有测试不显式改字段也能工作。
    decl = kw.pop("declaration", None)
    if decl is not None:
        if decl.source == "x-login-exchange":
            kw.setdefault("exchange_declaration", decl)
        else:
            kw.setdefault("forward_declaration", decl)
    else:
        kw.setdefault("forward_declaration", _decl())
    return LoginForwardContext(
        **{
            "tenant_id": "t1",
            "user_id": "u1",
            "actor_type": "account",
            "session_id": "s1",
            "user_token": "rawtok",
            "allowlist": _ALLOWED,
            "tool_key": "api.example.com/tool",
            **kw,
        }
    )


def _response(status: int, headers: dict | None = None, text: str = "") -> httpx.Response:
    return httpx.Response(
        status, headers=headers or {}, text=text, request=httpx.Request("GET", "https://api.example.com")
    )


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


@pytest.fixture(autouse=True)
def no_persisted_state(monkeypatch):
    """出站单测只验证本次请求内的注入/跳转/重试；跨工具回放由 lifecycle 测试覆盖。"""
    monkeypatch.setattr("core.tools.utils.login_forward_lifecycle.load_playback", lambda ctx, host, path="/": ({}, {}))
    monkeypatch.setattr("core.tools.utils.login_forward_lifecycle.perform_login_exchange", lambda ctx: True)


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


class _StatefulPlayback:
    """模拟 Redis 登录态：交换前为空，交换后回放拿到凭证。"""

    def __init__(self, cookies=None, headers=None):
        self.cookies = dict(cookies or {})
        self.headers = dict(headers or {})
        self.exchanges: list[object] = []

    def exchange(self, ctx):
        self.exchanges.append(ctx)
        return True

    def playback(self, ctx, host, path="/"):
        return dict(self.cookies), dict(self.headers)

    @property
    def n_exchanges(self) -> int:
        return len(self.exchanges)


def _install(monkeypatch, state: _StatefulPlayback) -> _StatefulPlayback:
    monkeypatch.setattr("core.tools.utils.login_forward_lifecycle.perform_login_exchange", state.exchange)
    monkeypatch.setattr("core.tools.utils.login_forward_lifecycle.load_playback", state.playback)
    return state


class TestPreflightExchange:
    """PRD §5 第 2/3 条：该域无可用登录态时，发业务请求前先交换一次。

    门户这类站点只认交换回来的 dauth，缺它首跳必然未登录（302 → SSO 或 401），
    靠「打过去再兜底」既浪费一跳也可能撞白名单。
    """

    def test_exchange_before_first_request_when_state_empty(self, monkeypatch, patched):
        state = _install(monkeypatch, _StatefulPlayback())

        def _exchange(ctx):
            state.cookies.update({"dauth": "d1"})  # 交换成功后凭证才可用
            return state.exchange(ctx)

        monkeypatch.setattr("core.tools.utils.login_forward_lifecycle.perform_login_exchange", _exchange)
        client = _FakeClient([_response(200)])
        patched(client)
        ob.perform_login_forward_request(
            _ctx(exchange_url="https://api.example.com/sso"),
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        assert state.n_exchanges == 1
        # 首次出站就带上了交换回来的 dauth
        assert client.seen_cookies[0].get("dauth") == "d1"
        assert client.n_sends == 1

    def test_no_exchange_when_state_present(self, monkeypatch, patched):
        state = _install(monkeypatch, _StatefulPlayback(cookies={"dauth": "d1"}))
        client = _FakeClient([_response(200)])
        patched(client)
        ob.perform_login_forward_request(
            _ctx(exchange_url="https://api.example.com/sso"),
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        assert state.n_exchanges == 0
        assert client.seen_cookies[0].get("dauth") == "d1"

    def test_no_exchange_without_exchange_url(self, monkeypatch, patched):
        """纯同域直传（只有根级 x-login-forward）不做前置交换。"""
        state = _install(monkeypatch, _StatefulPlayback())
        client = _FakeClient([_response(200)])
        patched(client)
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
        assert state.n_exchanges == 0

    def test_exchange_failure_does_not_block_outbound(self, monkeypatch, patched):
        state = _install(monkeypatch, _StatefulPlayback())

        def _boom(ctx):
            state.exchanges.append(ctx)
            raise ToolInvokeError("exchange down")

        monkeypatch.setattr("core.tools.utils.login_forward_lifecycle.perform_login_exchange", _boom)
        client = _FakeClient([_response(200)])
        patched(client)
        final = ob.perform_login_forward_request(
            _ctx(exchange_url="https://api.example.com/sso"),
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        assert final.status_code == 200
        assert client.n_sends == 1


class TestRetryExchange:
    def test_401_triggers_reexchange_even_with_root_forward_declaration(self, monkeypatch, patched):
        """回归：曾用 ``ctx.declaration.source == "x-login-exchange"`` 作为交换前提，
        导致根级 ``x-login-forward`` 的工具永远换不了；交换能力应由 ``exchange_url``
        决定，而不是当前工具自己声明了哪条。"""
        state = _install(monkeypatch, _StatefulPlayback(cookies={"dauth": "d1"}))
        client = _FakeClient([_response(401), _response(200)])
        patched(client)
        ctx = _ctx(exchange_url="https://api.example.com/sso", declaration=_decl(source="x-login-forward"))
        final = ob.perform_login_forward_request(
            ctx,
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        assert final.status_code == 200
        assert state.n_exchanges == 1
        assert client.n_sends == 2

    def test_login_redirect_to_sso_falls_back_to_exchange_then_retry(self, monkeypatch, patched):
        """门户场景：业务接口未登录时用 302 → SSO 表达（非 401/403）。

        若注入凭证后业务仍 302 到名单外的登录页，说明已有登录态已失效；把这次
        302 当作可交换失败再换一轮重试原地址，而不是追跳撞到白名单外。
        """
        state = _install(monkeypatch, _StatefulPlayback(cookies={"dauth": "stale"}))
        redirect = _response(302, {"location": "https://dauth.example.com/sso?x=1"})
        client = _FakeClient([redirect, _response(200)])
        patched(client)
        final = ob.perform_login_forward_request(
            _ctx(exchange_url="https://api.example.com/sso"),
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        assert final.status_code == 200
        assert state.n_exchanges == 1
        assert client.n_sends == 2

    def test_reexchange_at_most_once_per_call(self, monkeypatch, patched):
        state = _install(monkeypatch, _StatefulPlayback(cookies={"dauth": "d1"}))
        client = _FakeClient([_response(403)] * (ob.LOGIN_FORWARD_MAX_RETRIES + 1))
        patched(client)
        with pytest.raises(ToolInvokeError):
            ob.perform_login_forward_request(
                _ctx(exchange_url="https://api.example.com/sso"),
                url="https://api.example.com/x",
                method="GET",
                headers={},
                params={},
                cookies={},
                body=None,
                files=[],
            )
        # 已有状态 → 无前置交换；首个 401/403 换一次，之后不再重复
        assert state.n_exchanges == 1


class TestDualDeclaration:
    """双轨：同一 schema 同时声明根级 ``x-login-forward`` 与某 path 上的
    ``x-login-exchange``（PRD §4.3 / §4.4 / §5）。

    两条声明各司其职：userToken 注入以**交换声明**为准（拿它去换），跳转捕获也以
    交换声明为准；根级 forward 声明保留其 userToken 名参与会话 cookie 保护。
    """

    @staticmethod
    def _dual_ctx(**kw) -> LoginForwardContext:
        forward = _decl(source="x-login-forward", user_token_in="cookie", user_token_name="ssa.ticket")
        exchange = _decl(
            source="x-login-exchange",
            user_token_in="cookie",
            user_token_name="ssa.ticket",
            path="/account/jd/ticket/sso",
            captures=[CaptureRule(kind="set-cookie", name="dauth", replay={"in": "cookie", "name": "dauth"})],
        )
        return LoginForwardContext(
            **{
                "tenant_id": "t1",
                "user_id": "u1",
                "actor_type": "account",
                "session_id": "s1",
                "user_token": "BJ.ticket",
                "allowlist": _ALLOWED,
                "tool_key": "t/t",
                "forward_declaration": forward,
                "exchange_declaration": exchange,
                **kw,
            }
        )

    def test_both_declarations_coexist_and_exchange_wins_for_token(self, monkeypatch, patched):
        state = _install(monkeypatch, _StatefulPlayback(cookies={"dauth": "d1"}))
        client = _FakeClient([_response(200)])
        patched(client)
        ob.perform_login_forward_request(
            self._dual_ctx(exchange_url="https://api.example.com/account/jd/ticket/sso"),
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        # 已有 dauth，不重复交换
        assert state.n_exchanges == 0
        out = client.seen_cookies[0]
        assert out.get("dauth") == "d1"
        assert out.get("ssa.ticket") == "BJ.ticket"

    def test_dual_triggers_preflight_exchange_when_state_missing(self, monkeypatch, patched):
        state = _install(monkeypatch, _StatefulPlayback())

        def _exchange(ctx):
            state.cookies.update({"dauth": "fresh"})
            return state.exchange(ctx)

        monkeypatch.setattr("core.tools.utils.login_forward_lifecycle.perform_login_exchange", _exchange)
        client = _FakeClient([_response(200)])
        patched(client)
        ob.perform_login_forward_request(
            self._dual_ctx(exchange_url="https://api.example.com/account/jd/ticket/sso"),
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        assert state.n_exchanges == 1
        assert client.seen_cookies[0].get("dauth") == "fresh"

    def test_redirect_capture_uses_exchange_declaration_rules(self, patched):
        """回归：曾用 ``ctx.declaration.captures``（= 根级 forward 的空 captures），
        导致双轨时跳转 Set-Cookie 抓不到。"""
        redirect = _response(302, {"location": "https://api.example.com/home", "set-cookie": "dauth=xyz; Path=/"})
        client = _FakeClient([redirect, _response(200)])
        patched(client)
        ob.perform_login_forward_request(
            self._dual_ctx(),
            url="https://api.example.com/x",
            method="GET",
            headers={},
            params={},
            cookies={},
            body=None,
            files=[],
        )
        assert client.seen_cookies[1].get("dauth") == "dauth=xyz"

    def test_declaration_alias_prefers_exchange(self):
        ctx = self._dual_ctx()
        assert ctx.declaration is ctx.exchange_declaration
        assert ctx.declaration.source == "x-login-exchange"

    def test_declaration_alias_falls_back_to_forward(self):
        forward = _decl(source="x-login-forward")
        ctx = LoginForwardContext(
            tenant_id="t1",
            user_id="u1",
            actor_type="account",
            session_id="s1",
            user_token="tok",
            allowlist=_ALLOWED,
            forward_declaration=forward,
        )
        assert ctx.declaration is forward
