"""``_attach_login_forward_context`` user_id 命名空间切换单测 (U1.9.1-U1.9.5, 决策 7)。

锁定: ``run_binding.value.source == "trigger_login_binding"`` 且 ``trigger_id``
非空 → ``LoginForwardContext.user_id`` 切换为 ``trigger:{trigger_id}``; 否则走
默认 actor user_id 路径, 行为与改造前完全一致。

- U1.9.1 默认路径 (binding 无 source) → user_id 等于 actor.user_id
- U1.9.2 source=trigger_login_binding 且 trigger_id 存在 → user_id 加 ``trigger:`` 前缀
- U1.9.3 source=trigger_login_binding 但无 trigger_id → 防御性兜底, 不切换
- U1.9.4 source 是其他字符串 → 不切换
- U1.9.5 source 字段缺失 → 不切换
"""

import pytest

from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.node import http_surface as hs

_APP_ID = "app-1"
_SESSION = "sess-1"
_TENANT = "tenant-1"
_TRIGGER_ID = "trigger-uuid-abc"

_SCHEMA_ROOT = {
    "openapi": "3.0.0",
    "servers": [{"url": "https://api.example.com"}],
    "paths": {},
    "x-login-forward": {"userToken": {"in": "cookie", "name": "sid"}},
}


class _FakeSession:
    def scalar(self, stmt):
        raise AssertionError("spec is monkeypatched; DB must not be hit in this test")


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
    """复用 test_login_forward_actor.py 的夹具范式: 打桩 spec/actor/read_run_binding。"""

    from core.tools.custom_tool.tool import ApiTool
    from core.tools.utils.login_forward import LoginForwardDeclaration

    declaration = LoginForwardDeclaration(source="x-login-forward", user_token_in="cookie", user_token_name="sid")
    spec = ([declaration], _SCHEMA_ROOT)

    def make_tool():
        tool = ApiTool.__new__(ApiTool)
        tool._login_forward_ctx = None
        return tool

    def run(tool, body, actor, binding):
        monkeypatch.setattr(hs, "_login_forward_spec", lambda session, tid, pid: spec)
        monkeypatch.setattr(hs, "_session_actor", lambda app, key, sid: actor)
        monkeypatch.setattr("core.tools.utils.login_forward_store.read_run_binding", lambda tid, sid: binding)
        monkeypatch.setattr("core.tools.utils.login_forward_store.refresh_run_binding", lambda tid, sid: None)

        hs._attach_login_forward_context(
            request=_FakeRequest(app=_FakeApp()),
            body=body,
            tool=tool,
            session=_FakeSession(),
            tenant_id=_TENANT,
            provider_id="provider-a",
            tool_name="tool-a",
            key=_key(),
        )
        return tool

    return make_tool, run


class TestUserIdNamespaceSwitch:
    """U1.9.1 - U1.9.5 (决策 7 的最小加法)"""

    def test_u1_9_1_default_path_user_id_unchanged(self, attach_args):
        """U1.9.1 默认路径: binding 没有 source → user_id 用 actor 真实值, 行为与改造前一致"""
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={"user_token": "tok"},  # 无 source 字段
        )
        ctx = tool._login_forward_ctx
        assert ctx is not None
        assert ctx.user_id == "u42"
        assert not ctx.user_id.startswith("trigger:")

    def test_u1_9_2_trigger_login_binding_with_trigger_id_prefixes_user_id(self, attach_args):
        """U1.9.2 source=trigger_login_binding 且 trigger_id 存在 → user_id 加 ``trigger:`` 前缀"""
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={
                "user_token": "run_user_token_32",
                "source": "trigger_login_binding",
                "trigger_id": _TRIGGER_ID,
                "binding_id": "binding-1",
            },
        )
        ctx = tool._login_forward_ctx
        assert ctx is not None
        assert ctx.user_id == f"trigger:{_TRIGGER_ID}"

    def test_u1_9_3_trigger_login_binding_missing_trigger_id_falls_back(self, attach_args):
        """U1.9.3 source=trigger_login_binding 但 trigger_id 缺失/空 → 防御性兜底, 不切换"""
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={
                "user_token": "run_user_token_32",
                "source": "trigger_login_binding",
                # 故意缺 trigger_id
            },
        )
        ctx = tool._login_forward_ctx
        assert ctx is not None
        assert ctx.user_id == "u42"  # 兜底: 不带前缀

    def test_u1_9_4_other_source_string_not_switched(self, attach_args):
        """U1.9.4 source=其他字符串 → 不切换"""
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={
                "user_token": "tok",
                "source": "web_message",  # 非 trigger_login_binding
            },
        )
        ctx = tool._login_forward_ctx
        assert ctx is not None
        assert ctx.user_id == "u42"

    def test_u1_9_5_source_field_missing_not_switched(self, attach_args):
        """U1.9.5 binding 完全无 source 字段 → 不切换 (与 U1.9.1 一致, 单独锁定回归)"""
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={"user_token": "tok", "cookies": {}},  # 仅有 user_token
        )
        ctx = tool._login_forward_ctx
        assert ctx is not None
        assert ctx.user_id == "u42"


class TestServiceApiNamespaceSwitch:
    """M3 (TRD service-api §7): source=service_api_login_binding → user_id 切到
    ``service_api:{app_id}:{session_id}`` 命名空间 (两段都取自 value,不回查请求)。"""

    def test_service_api_binding_prefixes_user_id(self, attach_args):
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={
                "user_token": "tok",
                "source": "service_api_login_binding",
                "app_id": "app-x",
                "session_id": "sess-x",
            },
        )
        ctx = tool._login_forward_ctx
        assert ctx is not None
        assert ctx.user_id == "service_api:app-x:sess-x"

    def test_service_api_binding_missing_app_id_falls_back(self, attach_args):
        """关键字段缺失 → 防御性兜底,不切命名空间。"""
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={
                "user_token": "tok",
                "source": "service_api_login_binding",
                "session_id": "sess-x",
                # 故意缺 app_id
            },
        )
        ctx = tool._login_forward_ctx
        assert ctx is not None
        assert ctx.user_id == "u42"


class TestOfflineNamespaceLoginStateRefresh:
    """M3: 续 run_binding 时同步续脱机命名空间全部 login_state 键;
    web 用户路径(无 source)不续,行为与改造前一致。"""

    def _recorder(self, monkeypatch):
        calls: list[tuple[str, str]] = []
        monkeypatch.setattr(
            "core.tools.utils.login_forward_store.refresh_login_states",
            lambda tid, uid: calls.append((tid, uid)) or [],
        )
        return calls

    def test_trigger_source_refreshes_namespaced_login_states(self, attach_args, monkeypatch):
        calls = self._recorder(monkeypatch)
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={"user_token": "tok", "source": "trigger_login_binding", "trigger_id": _TRIGGER_ID},
        )
        assert calls == [(_TENANT, f"trigger:{_TRIGGER_ID}")]

    def test_service_api_source_refreshes_namespaced_login_states(self, attach_args, monkeypatch):
        calls = self._recorder(monkeypatch)
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={
                "user_token": "tok",
                "source": "service_api_login_binding",
                "app_id": "app-x",
                "session_id": "sess-x",
            },
        )
        assert calls == [(_TENANT, "service_api:app-x:sess-x")]

    def test_web_path_does_not_refresh_login_states(self, attach_args, monkeypatch):
        calls = self._recorder(monkeypatch)
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={"user_token": "tok"},  # web 路径: 无 source
        )
        assert calls == []

    def test_fallback_path_does_not_refresh_login_states(self, attach_args, monkeypatch):
        """source 声明了但关键字段缺失(兜底回 actor user) → 不续任何命名空间。"""
        calls = self._recorder(monkeypatch)
        make_tool, run = attach_args
        tool = make_tool()
        run(
            tool,
            {"session_id": _SESSION},
            actor=("account", "u42"),
            binding={"user_token": "tok", "source": "service_api_login_binding"},  # 缺 app_id/session_id
        )
        assert calls == []
