"""登录态转发出站 — 发消息入口单测。

锁定阶段 3 退出标准：
- 含声明且 userToken 非空时才写运行键；无声明/无 token 时零写入。
- 入站 userToken 从 cookie 或 header 按声明读取；缺失/空不写。
- 入站值经 CR/LF 清洗。
- 键写入走 ``login_forward_store.write_run_binding``（用 monkeypatch 隔离真实 Redis）。
"""

from core.tools.utils.login_forward import LoginForwardDeclaration
from services.login_forward_entry_service import _read_user_token, maybe_write_run_binding

DECL = LoginForwardDeclaration(
    source="x-login-forward",
    user_token_in="cookie",
    user_token_name="sid",
)


class TestReadUserToken:
    def test_cookie(self):
        assert _read_user_token(DECL, {"sid": "tok"}, {}) == "tok"

    def test_header(self):
        decl = LoginForwardDeclaration(
            source="x-login-forward",
            user_token_in="header",
            user_token_name="Authorization",
        )
        assert _read_user_token(decl, {}, {"Authorization": "Bearer x"}) == "Bearer x"

    def test_missing_empty(self):
        assert _read_user_token(DECL, {}, {}) == ""

    def test_strip_crlf(self):
        assert _read_user_token(DECL, {"sid": "a\r\nb"}, {}) == "ab"


class TestMaybeWriteRunBinding:
    def _run(self, monkeypatch, declarations, cookies=None, headers=None):
        written: dict[str, object] = {}
        monkeypatch.setattr(
            "services.login_forward_entry_service.write_run_binding",
            lambda **kw: written.update(kw),
        )
        result = maybe_write_run_binding(
            tenant_id="t1",
            session_id="s1",
            cookies=cookies or {},
            headers=headers or {},
            declarations=declarations,
        )
        return result, written

    def test_write_when_decl_and_token(self, monkeypatch):
        result, written = self._run(monkeypatch, [DECL], cookies={"sid": "tok", "other": "ck"})
        assert result is True
        assert written["user_token"] == "tok"
        assert written["session_id"] == "s1"
        assert written["cookies"] == {"sid": "tok", "other": "ck"}

    def test_no_write_when_no_decl(self, monkeypatch):
        result, written = self._run(monkeypatch, [])
        assert result is False
        assert written == {}

    def test_no_write_when_no_token(self, monkeypatch):
        result, written = self._run(monkeypatch, [DECL], cookies={})
        assert result is False
        assert written == {}

    def test_no_write_when_declarations_none(self, monkeypatch):
        result, written = self._run(monkeypatch, None)
        assert result is False
        assert written == {}


class _FakeDesiredConfig:
    def __init__(self, config_dict):
        self.config_dict = config_dict


class TestDesiredApiProviderIds:
    """数据源从 AppModelConfig.agent_mode 切到 Agent v2 dify_tools 后的读取逻辑。"""

    def _ids(self, monkeypatch, config_dict):
        from services.login_forward_entry_service import _desired_api_provider_ids

        monkeypatch.setattr(
            "services.agent_runtime_resolver.load_desired_config",
            lambda session, tenant_id, agent, runtime_role: _FakeDesiredConfig(config_dict),
        )
        return _desired_api_provider_ids(
            agent=object(), session=object(), tenant_id="t1", runtime_role="preview"
        )

    def test_extracts_only_api_provider_ids(self, monkeypatch):
        config = {
            "tools": {
                "dify_tools": [
                    {"provider_type": "api", "provider_id": "uuid-a"},
                    {"provider_type": "builtin", "provider_id": "builtin-x"},
                    {"provider_type": "mcp", "provider_id": "mcp-y"},
                    {"provider_type": "api", "provider_id": "uuid-b"},
                    {"provider_type": "api", "provider": "no-id"},
                ]
            }
        }
        assert self._ids(monkeypatch, config) == ["uuid-a", "uuid-b"]

    def test_empty_without_dify_tools(self, monkeypatch):
        assert self._ids(monkeypatch, {"tools": {}}) == []
        assert self._ids(monkeypatch, {}) == []

    def test_empty_when_no_desired_config(self, monkeypatch):
        monkeypatch.setattr(
            "services.agent_runtime_resolver.load_desired_config",
            lambda *a, **kw: None,
        )
        from services.login_forward_entry_service import _desired_api_provider_ids

        assert _desired_api_provider_ids(object(), object(), "t1", "preview") == []