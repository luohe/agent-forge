"""Console-side tool-call execution 单测（agent-node-db-decouple Phase 3.2）。

这些用例从 Node 侧 ``http_surface`` 时代的两个测试文件平移而来
（``test_login_forward_actor.py`` / ``test_http_surface_trigger_login_binding.py``），
锁定搬到 console 后行为不变：

- ``login_forward_spec``：无声明 / 无 provider / 解析失败 → None；登录工具 →
  ``(declarations, root)``。
- ``attach_login_forward_context``：非 ApiTool / 无声明 / 缺 ``session_id`` /
  actor 未知 / 无运行键 → 零变异；全部就绪 → 挂正确的 ``LoginForwardContext``。
  actor 现在是入参（Node 从 session store 记录后经 CONTROL_TOKEN 通道转交），
  不再从 aiohttp app 状态查取；回调体伪造字段一律忽略。
- 决策 7 user_id 命名空间切换（trigger / service_api source）。
- ``delete_login_run_binding``（D3）与 ``login_forward_error_text``（PRD §8）文案。

依赖真实 Redis / DB 的部分经 monkeypatch 隔离：注入假 session 与
``read_run_binding``；``login_forward_spec`` 直接打桩跳过 DB。
"""

import pytest

from services import agent_node_tool_call_service as svc

_SESSION = "sess-1"
_TENANT = "tenant-1"
_TRIGGER_ID = "trigger-uuid-abc"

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


@pytest.fixture
def attach_args(monkeypatch):
    """返回 (make_tool, run)，打桩 spec/refresh/read_run_binding。

    ``make_tool`` 用 ``ApiTool.__new__`` 构造真实 ApiTool 实例（跳过 __init__）以通过
    ``attach_login_forward_context`` 的 ``isinstance(tool, ApiTool)`` 守卫。
    """

    from core.tools.custom_tool.tool import ApiTool

    def make_tool():
        tool = ApiTool.__new__(ApiTool)
        tool._login_forward_ctx = None
        return tool

    def run(tool, body, spec, actor, binding):
        monkeypatch.setattr(svc, "login_forward_spec", lambda session, tid, pid: spec)
        # read_run_binding 在 attach_login_forward_context 内懒加载，从源模块打桩。
        monkeypatch.setattr("core.tools.utils.login_forward_store.read_run_binding", lambda tid, sid: binding)

        svc.attach_login_forward_context(
            body=body,
            tool=tool,
            session=_FakeSession(),
            tenant_id="t1",
            provider_id="provider-a",
            tool_name="tool-a",
            actor=actor,
        )
        return tool

    return make_tool, run


@pytest.fixture
def attach_with_spec(monkeypatch):
    """决策 7 用例专用夹具：固定 x-login-forward 声明，打桩 refresh 系列。"""

    from core.tools.custom_tool.tool import ApiTool
    from core.tools.utils.login_forward import LoginForwardDeclaration

    declaration = LoginForwardDeclaration(source="x-login-forward", user_token_in="cookie", user_token_name="sid")
    spec = ([declaration], _SCHEMA_ROOT)

    def make_tool():
        tool = ApiTool.__new__(ApiTool)
        tool._login_forward_ctx = None
        return tool

    def run(tool, body, actor, binding):
        monkeypatch.setattr(svc, "login_forward_spec", lambda session, tid, pid: spec)
        monkeypatch.setattr("core.tools.utils.login_forward_store.read_run_binding", lambda tid, sid: binding)
        monkeypatch.setattr("core.tools.utils.login_forward_store.refresh_run_binding", lambda tid, sid: None)

        svc.attach_login_forward_context(
            body=body,
            tool=tool,
            session=_FakeSession(),
            tenant_id=_TENANT,
            provider_id="provider-a",
            tool_name="tool-a",
            actor=actor,
        )
        return tool

    return make_tool, run


def test_execute_tool_forwards_conversation_key_without_changing_login_session(monkeypatch):
    session = object()

    class SessionContext:
        def __enter__(self):
            return session

        def __exit__(self, *_args):
            return False

    class Tool:
        _login_forward_ctx = None

        def __init__(self):
            self.invoke_kwargs = None

        def invoke(self, **kwargs):
            self.invoke_kwargs = kwargs
            return iter(())

    tool = Tool()
    login_bodies = []
    monkeypatch.setattr(svc.session_factory, "create_session", lambda: SessionContext())
    monkeypatch.setattr(svc, "resolve_tenant_id_from_app", lambda _session, _app_id: "tenant-1")
    monkeypatch.setattr(svc.ToolManager, "get_agent_tool_runtime", lambda **_kwargs: tool)
    monkeypatch.setattr(svc, "attach_login_forward_context", lambda **kwargs: login_bodies.append(kwargs["body"]))

    svc.execute_node_tool_call(
        app_id="app-1",
        provider_type="builtin",
        provider_id="provider-a",
        tool_name="tool-a",
        credential_ref_id=None,
        tool_parameters={},
        sets=[],
        session_id="platform-session",
        conversation_key="browser-key-a",
        actor=("account", "user-1"),
        instance_id="instance-1",
        generation=1,
    )

    assert tool.invoke_kwargs["session"] is session
    assert tool.invoke_kwargs["conversation_id"] == "browser-key-a"
    assert login_bodies[0]["session_id"] == "platform-session"


class TestLoginForwardSpec:
    def test_no_declaration_returns_none(self):
        from core.tools.utils.login_forward import parse_login_forward

        # 纯函数路径：无声明 root → 空列表（login_forward_spec 据此返回 None）。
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
        """B2：run 归属已由 Node 入站 middleware 核对，上下文只回填
        instance/generation 作审计痕迹，不做二次比较。"""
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

    def test_actor_from_relayed_argument_not_body(self, attach_args):
        """归属比对拒绝跨会话读取：actor 取自 Node 转交的入参（真实记录），而非 body。

        body 里可以伪造 ``user_id``/``actor_type`` 字段，注入的上下文必须忽略它们，
        只采用 actor 参数（Node 按 (app_id, role, session_id) 从 session store 查到
        后经 CONTROL_TOKEN 通道转交的真实 actor）。
        """

        from core.tools.utils.login_forward import LoginForwardDeclaration

        make_tool, run = attach_args
        tool = make_tool()

        # body 同时携带伪造字段，必须被忽略。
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


class TestUserIdNamespaceSwitch:
    """U1.9.1 - U1.9.5 与 service-api M3（决策 7 的最小加法）"""

    def test_u1_9_1_default_path_user_id_unchanged(self, attach_with_spec):
        """U1.9.1 默认路径: binding 没有 source → user_id 用 actor 真实值, 行为与改造前一致"""
        make_tool, run = attach_with_spec
        tool = make_tool()
        run(tool, {"session_id": _SESSION}, actor=("account", "user-1"), binding={"user_token": "tok"})
        assert tool._login_forward_ctx.user_id == "user-1"

    def test_u1_9_2_trigger_login_binding_with_trigger_id_prefixes_user_id(self, attach_with_spec):
        """U1.9.2: source=trigger_login_binding 且 trigger_id 存在 → user_id 加 trigger: 前缀"""
        make_tool, run = attach_with_spec
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "user-1"),
            binding={"user_token": "tok", "source": "trigger_login_binding", "trigger_id": _TRIGGER_ID},
        )
        assert tool._login_forward_ctx.user_id == f"trigger:{_TRIGGER_ID}"

    def test_u1_9_3_trigger_login_binding_missing_trigger_id_falls_back(self, attach_with_spec):
        """U1.9.3: source=trigger_login_binding 但无 trigger_id → 防御性兜底, 不切换"""
        make_tool, run = attach_with_spec
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "user-1"),
            binding={"user_token": "tok", "source": "trigger_login_binding"},
        )
        assert tool._login_forward_ctx.user_id == "user-1"

    def test_u1_9_4_other_source_string_not_switched(self, attach_with_spec):
        """U1.9.4: source 是其他字符串 → 不切换"""
        make_tool, run = attach_with_spec
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "user-1"),
            binding={"user_token": "tok", "source": "something_else"},
        )
        assert tool._login_forward_ctx.user_id == "user-1"

    def test_u1_9_5_source_field_missing_not_switched(self, attach_with_spec):
        """U1.9.5: source 字段缺失 → 不切换"""
        make_tool, run = attach_with_spec
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "user-1"),
            binding={"user_token": "tok", "trigger_id": _TRIGGER_ID},
        )
        assert tool._login_forward_ctx.user_id == "user-1"

    def test_service_api_binding_prefixes_user_id(self, attach_with_spec):
        """M3: source=service_api_login_binding → user_id 切到 service_api:{app}:{session}"""
        make_tool, run = attach_with_spec
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("service_end_user", "eu-1"),
            binding={
                "user_token": "tok",
                "source": "service_api_login_binding",
                "app_id": "app-9",
                "session_id": "sess-9",
            },
        )
        assert tool._login_forward_ctx.user_id == "service_api:app-9:sess-9"

    def test_service_api_binding_missing_app_id_falls_back(self, attach_with_spec):
        """M3 防御性兜底: source=service_api 但关键字段缺失 → 不切, 保持 actor user_id"""
        make_tool, run = attach_with_spec
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("service_end_user", "eu-1"),
            binding={"user_token": "tok", "source": "service_api_login_binding", "session_id": "sess-9"},
        )
        assert tool._login_forward_ctx.user_id == "eu-1"


class TestOfflineNamespaceRefresh:
    """M3: 脱机命名空间下续 run_binding 时同步续 login_state 键。"""

    def test_trigger_source_refreshes_namespaced_login_states(self, attach_with_spec, monkeypatch):
        make_tool, run = attach_with_spec
        calls: list[tuple[str, str]] = []
        monkeypatch.setattr(
            "core.tools.utils.login_forward_store.refresh_login_states",
            lambda tenant, user: calls.append((tenant, user)),
        )
        run(
            make_tool(),
            {"session_id": _SESSION},
            actor=("account", "user-1"),
            binding={"user_token": "tok", "source": "trigger_login_binding", "trigger_id": _TRIGGER_ID},
        )
        assert calls == [(_TENANT, f"trigger:{_TRIGGER_ID}")]

    def test_service_api_source_refreshes_namespaced_login_states(self, attach_with_spec, monkeypatch):
        make_tool, run = attach_with_spec
        calls: list[tuple[str, str]] = []
        monkeypatch.setattr(
            "core.tools.utils.login_forward_store.refresh_login_states",
            lambda tenant, user: calls.append((tenant, user)),
        )
        run(
            make_tool(),
            {"session_id": _SESSION},
            actor=("service_end_user", "eu-1"),
            binding={
                "user_token": "tok",
                "source": "service_api_login_binding",
                "app_id": "app-9",
                "session_id": "sess-9",
            },
        )
        assert calls == [(_TENANT, "service_api:app-9:sess-9")]

    def test_web_path_does_not_refresh_login_states(self, attach_with_spec, monkeypatch):
        make_tool, run = attach_with_spec
        calls: list[tuple[str, str]] = []
        monkeypatch.setattr(
            "core.tools.utils.login_forward_store.refresh_login_states",
            lambda tenant, user: calls.append((tenant, user)),
        )
        run(
            make_tool(),
            {"session_id": _SESSION},
            actor=("account", "user-1"),
            binding={"user_token": "tok"},
        )
        assert calls == []

    def test_fallback_path_does_not_refresh_login_states(self, attach_with_spec, monkeypatch):
        make_tool, run = attach_with_spec
        calls: list[tuple[str, str]] = []
        monkeypatch.setattr(
            "core.tools.utils.login_forward_store.refresh_login_states",
            lambda tenant, user: calls.append((tenant, user)),
        )
        run(
            make_tool(),
            {"session_id": _SESSION},
            actor=("account", "user-1"),
            binding={"user_token": "tok", "source": "trigger_login_binding"},  # 缺 trigger_id → 兜底不切换
        )
        assert calls == []


class TestDeleteRunBinding:
    """D3 tool-call-end DEL 的行为（阶段 6 退出标准）。"""

    def _del(self, monkeypatch, actor, session_id: str | None = _SESSION):
        calls: list[tuple[str, str]] = []

        monkeypatch.setattr(
            "core.tools.utils.login_forward_store.delete_run_binding",
            lambda tid, sid: calls.append((tid, sid)),
        )
        svc.delete_login_run_binding("t1", session_id=session_id, actor=actor)
        return calls

    def test_deletes_own_key_when_actor_confirmed(self, monkeypatch):
        calls = self._del(monkeypatch, actor=("account", "u1"))
        assert calls == [("t1", _SESSION)]

    def test_noop_when_missing_session_id(self, monkeypatch):
        assert self._del(monkeypatch, actor=("account", "u1"), session_id=None) == []

    def test_noop_when_unknown_actor(self, monkeypatch):
        assert self._del(monkeypatch, actor=None) == []

    def test_noop_non_fatal_when_delete_raises(self, monkeypatch):
        def boom(tid, sid):
            raise RuntimeError("redis down")

        monkeypatch.setattr("core.tools.utils.login_forward_store.delete_run_binding", boom)
        # 不抛异常。
        svc.delete_login_run_binding("t1", session_id=_SESSION, actor=("account", "u1"))


class TestLoginForwardErrorText:
    """PRD §8 提示文案映射：不泄露堆栈与内部措辞、不含敏感值。"""

    def test_ssrf_maps_to_target_message(self):
        from core.tools.errors import ToolSSRFError

        text = svc.login_forward_error_text("tool-a", ToolSSRFError("blocked"))
        assert "tool-a" in text
        assert "SSRF" in text
        assert "blocked" not in text  # 不含内部原文

    def test_allowlist_maps_to_denied_message(self):
        from core.tools.errors import ToolInvokeError

        msg = "login-state forward target is not in the business allowlist"
        text = svc.login_forward_error_text("tool-a", ToolInvokeError(msg))
        assert "允许名单" in text or "allowlist" in text.lower()

    def test_retry_exhausted_maps_to_retry_message(self):
        from core.tools.errors import ToolInvokeError

        text = svc.login_forward_error_text("tool-a", ToolInvokeError("login-state forward received 401 after retries"))
        assert "仍然失败" in text

    def test_generic_maps_to_relogin_message(self):
        from core.tools.errors import ToolInvokeError

        text = svc.login_forward_error_text("tool-a", ToolInvokeError("some internal detail"))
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

        text = svc.login_forward_error_text(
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

        text = svc.login_forward_error_text(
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
            text = svc.login_forward_error_text("tool-a", outer, tool=_Tool())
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
            text = svc.login_forward_error_text("tool-a", outer, tool=_Tool())
        assert "凭证已失效" in text
        assert "仍然失败" not in text

    def test_no_cause_falls_back_to_allowlist_message(self):
        """无 cause（用户手动跳名单外）时保留原有 allowlist 文案。"""
        from core.tools.errors import ToolInvokeError

        text = svc.login_forward_error_text(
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
            text = svc.login_forward_error_text("tool-a", outer)
        assert "凭证已失效" not in text
        # 落到「重试」文案分支
        assert "仍然失败" in text or "超时" in text


class TestToolResultText:
    """SDK content 映射：各类 ToolInvokeMessage 的降级文案。"""

    def test_empty_messages_yield_marker(self):
        result = svc.tool_result_text([])
        assert result == {"content": [{"type": "text", "text": "(tool returned no textual output)"}]}

    def test_text_message_becomes_text_content(self):
        from core.tools.entities.tool_entities import ToolInvokeMessage

        message = ToolInvokeMessage(
            type=ToolInvokeMessage.MessageType.TEXT,
            message=ToolInvokeMessage.TextMessage(text="hello"),
        )
        assert svc.tool_result_text([message]) == {"content": [{"type": "text", "text": "hello"}]}


class TestKnowledgeResultText:
    def test_empty_results_explicit_marker(self):
        result = svc.knowledge_result_text("set-1", "q", [])
        assert "No relevant knowledge base results" in result["content"][0]["text"]

    def test_results_formatted_and_truncated(self):
        class _Meta:
            dataset_name = "ds"
            document_name = "doc"
            score = 0.5

        class _Source:
            metadata = _Meta()
            title = "T"
            content = "x" * 3000

        result = svc.knowledge_result_text("set-1", "q", [_Source()])
        text = result["content"][0]["text"]
        assert "Knowledge retrieval results for set 'set-1'" in text
        assert "1. Title: T" in text
        assert len(text) <= 4000  # 单条 content 截断 2000 后总行数有界
