"""登录态 actor 核对 + 上下文注入单测（阶段 4 退出标准）。

锁定：
- ``_login_forward_spec``：无声明 / 无 provider / 解析失败 → None；登录工具 →
  ``(declarations, root)``。
- ``_attach_login_forward_context``：非 ApiTool / 无声明 / 缺 ``session_id`` /
  actor 未知 / 无运行键 → 零变异（不挂上下文）；全部就绪 → 挂正确的
  ``LoginForwardContext``（真实 actor + userToken + 白名单），且不信任回调体里的
  ``session_id`` 归属（伪造 payload 不改变 actor）。

依赖真实 Redis / DB / aiohttp 的部分经 monkeypatch 隔离：注入假 session、
``_session_actor``、``read_run_binding`` 与一个只读 ``_login_forward_spec``，
``web.Request``/``web.Application`` 用测试桩。
"""

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.node import http_surface as hs

_APP_ID = "app-1"
_SESSION = "sess-1"

# 一段带 x-login-forward 声明的精简 OpenAPI。
_SCHEMA_ROOT = {
    "openapi": "3.0.0",
    "servers": [{"url": "https://api.example.com"}],
    "paths": {},
    "x-login-forward": {"userToken": {"in": "cookie", "name": "sid"}},
}


class _FakeSession:
    def scalar(self, stmt):
        raise AssertionError("spec is monkeypatched; DB must not be hit in actor tests")


class _FakeRequest:
    def __init__(self, app):
        self.app = app


class _FakeApp:
    def get(self, key):
        return None

    def __setitem__(self, key, value):
        pass


def _key():
    return RuntimeInstanceKey(app_id=_APP_ID, role=RuntimeRole.PREVIEW)


@pytest.fixture
def attach_args(monkeypatch):
    """返回 (make_tool, run)，打桩 spec/actor/read_run_binding。

    ``make_tool`` 用 ``ApiTool.__new__`` 构造真实 ApiTool 实例（跳过 __init__）以通过
    ``_attach_login_forward_context`` 的 ``isinstance(tool, ApiTool)`` 守卫。
    """

    from core.tools.custom_tool.tool import ApiTool

    def make_tool():
        tool = ApiTool.__new__(ApiTool)
        tool._login_forward_ctx = None
        return tool

    def run(tool, body, spec, actor, binding):
        monkeypatch.setattr(hs, "_login_forward_spec", lambda session, tid, pid: spec)
        monkeypatch.setattr(hs, "_session_actor", lambda app, key, sid: actor)
        # read_run_binding 在 _attach_login_forward_context 内懒加载，从源模块打桩。
        monkeypatch.setattr("core.tools.utils.login_forward_store.read_run_binding", lambda tid, sid: binding)

        hs._attach_login_forward_context(
            request=_FakeRequest(app=_FakeApp()),
            body=body,
            tool=tool,
            session=_FakeSession(),
            tenant_id="t1",
            provider_id="provider-a",
            tool_name="tool-a",
            key=_key(),
        )
        return tool

    return make_tool, run


class TestLoginForwardSpec:
    def test_no_declaration_returns_none(self):
        from core.tools.utils.login_forward import parse_login_forward

        # 纯函数路径：无声明 root → 空列表（_login_forward_spec 据此返回 None）。
        root = {"openapi": "3.0.0", "paths": {}, "servers": [{"url": "https://api.example.com"}]}
        assert parse_login_forward(root) == []

    def test_login_tool_returns_declarations_and_root(self):
        from core.tools.utils.login_forward import parse_login_forward

        decls = parse_login_forward(_SCHEMA_ROOT)
        assert len(decls) == 1
        assert decls[0].user_token_in == "cookie"
        assert decls[0].user_token_name == "sid"


class TestAttachNoMutation:
    def test_non_api_tool_no_mutation(self, attach_args):
        make_tool, run = attach_args

        class NotApiTool:
            pass

        tool = NotApiTool()
        run(tool, {"session_id": _SESSION}, spec=([object()], _SCHEMA_ROOT), actor=("account", "u1"), binding={})
        assert not hasattr(tool, "_login_forward_ctx")

    def test_no_spec_no_mutation(self, attach_args):
        make_tool, run = attach_args
        tool = make_tool()
        run(tool, {"session_id": _SESSION}, spec=None, actor=("account", "u1"), binding={"user_token": "tok"})
        assert tool._login_forward_ctx is None

    def test_missing_session_id_no_mutation(self, attach_args):
        make_tool, run = attach_args
        tool = make_tool()
        run(tool, {}, spec=([object()], _SCHEMA_ROOT), actor=("account", "u1"), binding={"user_token": "tok"})
        assert tool._login_forward_ctx is None

    def test_unknown_actor_no_mutation(self, attach_args):
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            spec=([object()], _SCHEMA_ROOT),
            actor=None,
            binding={"user_token": "tok"},
        )
        assert tool._login_forward_ctx is None

    def test_no_run_binding_no_mutation(self, attach_args):
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            spec=([object()], _SCHEMA_ROOT),
            actor=("account", "u1"),
            binding=None,
        )
        assert tool._login_forward_ctx is None


class TestAttachContext:
    def test_attaches_context_with_real_actor_and_token(self, attach_args):
        from core.tools.utils.login_forward import LoginForwardContext, LoginForwardDeclaration

        make_tool, run = attach_args
        declaration = LoginForwardDeclaration(source="x-login-forward", user_token_in="cookie", user_token_name="sid")
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            spec=([declaration], _SCHEMA_ROOT),
            actor=("end_user", "u42"),
            binding={"user_token": "recovered-token"},
        )
        ctx = tool._login_forward_ctx
        assert isinstance(ctx, LoginForwardContext)
        assert ctx.user_id == "u42"
        assert ctx.actor_type == "end_user"
        assert ctx.session_id == _SESSION
        assert ctx.user_token == "recovered-token"
        assert ctx.declaration is declaration
        # 白名单由 _SCHEMA_ROOT.servers 计算。
        assert ctx.allowlist.hosts == ["https://api.example.com:443"]
        assert ctx.tool_key == "provider-a\x00tool-a"
        # 根声明不携带交换地址。
        assert ctx.exchange_url == ""

    def test_exchange_url_built_from_servers_and_decl_path(self, attach_args):
        from core.tools.utils.login_forward import LoginForwardDeclaration

        make_tool, run = attach_args
        declaration = LoginForwardDeclaration(
            source="x-login-exchange",
            user_token_in="cookie",
            user_token_name="sid",
            path="/login",
            method="post",
        )
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            spec=([declaration], _SCHEMA_ROOT),
            actor=("end_user", "u42"),
            binding={"user_token": "recovered-token"},
        )
        assert tool._login_forward_ctx.exchange_url == "https://api.example.com/login"
        assert tool._login_forward_ctx.exchange_method == "post"

    def test_runner_identity_recorded_for_audit(self, attach_args):
        """B2：run 归属已由 ``_authenticate_runner_outbound`` middleware 核对，
        上下文只回填 instance/generation 作审计痕迹，不做二次比较。"""
        from core.tools.utils.login_forward import LoginForwardDeclaration

        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION, "instance_id": "inst-7", "generation": 5},
            spec=(
                [LoginForwardDeclaration(source="x-login-forward", user_token_in="cookie", user_token_name="sid")],
                _SCHEMA_ROOT,
            ),
            actor=("account", "u1"),
            binding={"user_token": "tok"},
        )
        ctx = tool._login_forward_ctx
        assert ctx.runner_instance_id == "inst-7"
        assert ctx.runner_generation == 5

    def test_runner_identity_absent_defaults_to_empty(self, attach_args):
        from core.tools.utils.login_forward import LoginForwardDeclaration

        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            spec=(
                [LoginForwardDeclaration(source="x-login-forward", user_token_in="cookie", user_token_name="sid")],
                _SCHEMA_ROOT,
            ),
            actor=("account", "u1"),
            binding={"user_token": "tok"},
        )
        assert tool._login_forward_ctx.runner_instance_id == ""
        assert tool._login_forward_ctx.runner_generation == 0

    def test_actor_from_session_store_not_body(self, attach_args):
        """归属比对拒绝跨会话读取：actor 取自 _session_actor(真实记录)，而非 body。

        body 里可以伪造 ``user_id``/``actor_type`` 字段，注入的上下文必须忽略它们，
        只采用 _session_actor 按 (app_id, role, session_id) 查到的真实 actor。
        """

        from core.tools.utils.login_forward import LoginForwardDeclaration

        make_tool, run = attach_args
        tool = make_tool()

        # body 同时携带伪造字段，必须被忽略；actor 只来自 _session_actor。
        run(
            tool,
            {
                "session_id": _SESSION,
                "user_id": "spoofed-user",
                "actor_type": "spoofed-actor",
                "tenant_id": "spoofed-tenant",
            },
            spec=(
                [LoginForwardDeclaration(source="x-login-forward", user_token_in="cookie", user_token_name="sid")],
                _SCHEMA_ROOT,
            ),
            actor=("account", "real-user-from-store"),
            binding={"user_token": "recovered-token"},
        )
        ctx = tool._login_forward_ctx
        assert ctx.user_id == "real-user-from-store"
        assert ctx.actor_type == "account"
        assert ctx.user_id != "spoofed-user"


class TestDeleteRunBinding:
    """D3 tool-call-end DEL 的行为（阶段 6 退出标准）。"""

    def _del(self, monkeypatch, actor, session_id: str | None = _SESSION):
        calls: list[tuple[str, str]] = []

        monkeypatch.setattr(hs, "_session_actor", lambda app, key, sid: actor)
        monkeypatch.setattr(
            "core.tools.utils.login_forward_store.delete_run_binding",
            lambda tid, sid: calls.append((tid, sid)),
        )
        hs._delete_login_run_binding(_FakeApp(), "t1", _key(), session_id=session_id)
        return calls

    def test_deletes_own_key_when_actor_confirmed(self, monkeypatch):
        calls = self._del(monkeypatch, actor=("account", "u1"))
        assert calls == [("t1", _SESSION)]

    def test_noop_when_missing_session_id(self, monkeypatch):
        assert self._del(monkeypatch, actor=("account", "u1"), session_id=None) == []

    def test_noop_when_unknown_actor(self, monkeypatch):
        assert self._del(monkeypatch, actor=None) == []

    def test_noop_non_fatal_when_delete_raises(self, monkeypatch):
        monkeypatch.setattr(hs, "_session_actor", lambda app, key, sid: ("account", "u1"))

        def boom(tid, sid):
            raise RuntimeError("redis down")

        monkeypatch.setattr("core.tools.utils.login_forward_store.delete_run_binding", boom)
        # 不抛异常。
        hs._delete_login_run_binding(_FakeApp(), "t1", _key(), session_id=_SESSION)


class TestLoginForwardErrorText:
    """PRD §8 提示文案映射：不泄露堆栈与内部措辞、不含敏感值。"""

    def test_ssrf_maps_to_target_message(self):
        from core.tools.errors import ToolSSRFError

        text = hs._login_forward_error_text("tool-a", ToolSSRFError("blocked"))
        assert "tool-a" in text
        assert "SSRF" in text
        assert "blocked" not in text  # 不含内部原文

    def test_allowlist_maps_to_denied_message(self):
        from core.tools.errors import ToolInvokeError

        msg = "login-state forward target is not in the business allowlist"
        text = hs._login_forward_error_text("tool-a", ToolInvokeError(msg))
        assert "允许名单" in text or "allowlist" in text.lower()

    def test_retry_exhausted_maps_to_retry_message(self):
        from core.tools.errors import ToolInvokeError

        text = hs._login_forward_error_text("tool-a", ToolInvokeError("login-state forward received 401 after retries"))
        assert "仍然失败" in text

    def test_generic_maps_to_relogin_message(self):
        from core.tools.errors import ToolInvokeError

        text = hs._login_forward_error_text("tool-a", ToolInvokeError("some internal detail"))
        assert "登录入口" in text
        assert "some internal detail" not in text

    def test_passthrough_timeout_does_not_mention_exchange(self):
        """纯 x-login-forward（无交换）重试失败时不能提示"重新交换"。"""
        from core.tools.errors import ToolInvokeError
        from core.tools.utils.login_forward import LoginForwardContext, LoginForwardDeclaration

        ctx = LoginForwardContext(
            tenant_id="t1",
            user_id="u1",
            actor_type="account",
            session_id="s1",
            user_token="tok",
            forward_declaration=LoginForwardDeclaration(
                source="x-login-forward", user_token_in="cookie", user_token_name="sid"
            ),
            allowlist=None,  # type: ignore[arg-type]
            exchange_url="",
        )

        class _Tool:
            _login_forward_ctx = ctx

        text = hs._login_forward_error_text(
            "tool-a", ToolInvokeError("login-state forward transport failed after retries: timed out"), tool=_Tool()
        )
        assert "超时" in text
        assert "交换" not in text  # 纯透传没有交换环节

    def test_exchange_timeout_still_mentions_reexchange(self):
        from core.tools.errors import ToolInvokeError
        from core.tools.utils.login_forward import LoginForwardContext, LoginForwardDeclaration

        ctx = LoginForwardContext(
            tenant_id="t1",
            user_id="u1",
            actor_type="account",
            session_id="s1",
            user_token="tok",
            exchange_declaration=LoginForwardDeclaration(
                source="x-login-exchange", user_token_in="cookie", user_token_name="sid"
            ),
            allowlist=None,  # type: ignore[arg-type]
            exchange_url="https://api.example.com/login",
        )

        class _Tool:
            _login_forward_ctx = ctx

        text = hs._login_forward_error_text(
            "tool-a", ToolInvokeError("login-state forward transport failed after retries: timed out"), tool=_Tool()
        )
        assert "交换" in text

    def test_exchange_failure_cause_overrides_allowlist_message(self):
        """交换失败后再撞 allowlist 检查：文案要归因到凭证失效，而不是「不在允许名单」。"""
        from core.tools.errors import ToolInvokeError
        from core.tools.utils.login_forward import LoginForwardContext, LoginForwardDeclaration

        ctx = LoginForwardContext(
            tenant_id="t1",
            user_id="u1",
            actor_type="account",
            session_id="s1",
            user_token="tok",
            exchange_declaration=LoginForwardDeclaration(
                source="x-login-exchange", user_token_in="cookie", user_token_name="sso.ticket"
            ),
            allowlist=None,  # type: ignore[arg-type]
            exchange_url="https://api.example.com/login",
        )

        class _Tool:
            _login_forward_ctx = ctx

        exchange_fail = ToolInvokeError("login-state exchange failed with status 401")
        try:
            try:
                raise exchange_fail
            except ToolInvokeError as exc:
                raise ToolInvokeError("login-state forward redirect left the business allowlist") from exc
        except ToolInvokeError as outer:
            text = hs._login_forward_error_text("tool-a", outer, tool=_Tool())
        assert "凭证已失效" in text or "登录凭证" in text
        assert "允许名单" not in text

    def test_exchange_failure_cause_overrides_retry_exhausted_message(self):
        """401 重试耗尽但根因是交换失败：文案指向凭证失效，而非「仍然失败」。"""
        from core.tools.errors import ToolInvokeError
        from core.tools.utils.login_forward import LoginForwardContext, LoginForwardDeclaration

        ctx = LoginForwardContext(
            tenant_id="t1",
            user_id="u1",
            actor_type="account",
            session_id="s1",
            user_token="tok",
            exchange_declaration=LoginForwardDeclaration(
                source="x-login-exchange", user_token_in="cookie", user_token_name="sso.ticket"
            ),
            allowlist=None,  # type: ignore[arg-type]
            exchange_url="https://api.example.com/login",
        )

        class _Tool:
            _login_forward_ctx = ctx

        exchange_fail = ToolInvokeError("login-state exchange did not yield any capture values")
        try:
            try:
                raise exchange_fail
            except ToolInvokeError as exc:
                raise ToolInvokeError("login-state forward received 403 after retries") from exc
        except ToolInvokeError as outer:
            text = hs._login_forward_error_text("tool-a", outer, tool=_Tool())
        assert "凭证已失效" in text
        assert "仍然失败" not in text

    def test_no_cause_falls_back_to_allowlist_message(self):
        """无 cause（用户手动跳名单外）时保留原有 allowlist 文案。"""
        from core.tools.errors import ToolInvokeError

        text = hs._login_forward_error_text(
            "tool-a", ToolInvokeError("login-state forward redirect left the business allowlist")
        )
        assert "允许名单" in text
        assert "凭证已失效" not in text

    def test_unrelated_cause_does_not_trigger_attribution(self):
        """cause 与交换无关（如网络错误）时不应误判为凭证失效。"""
        from core.tools.errors import ToolInvokeError

        cause = ToolInvokeError("ConnectionRefused")
        try:
            try:
                raise cause
            except ToolInvokeError as exc:
                raise ToolInvokeError("login-state forward transport failed after retries") from exc
        except ToolInvokeError as outer:
            text = hs._login_forward_error_text("tool-a", outer)
        assert "凭证已失效" not in text
        # 落到「重试」文案分支
        assert "仍然失败" in text or "超时" in text
