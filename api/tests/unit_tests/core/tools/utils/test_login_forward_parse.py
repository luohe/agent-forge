"""登录态声明解析与白名单单测。

锁定 TRD §1 / 契约 §4.3 / 阶段 2 退出标准：
- 根 ``x-login-forward`` 与操作 ``x-login-exchange`` 解析。
- ``userToken`` 必填校验（缺 ``in``/``name``、非 cookie/header → None）。
- ``forward`` 默认 ``all``；``capture`` 解析 set-cookie/header/body + replay。
- 白名单仅由 ``servers`` 主机构成、仅 https、协议/主机/端口一致；交换地址不并入。
- 值清洗：CR/LF/控制字符剥离，非法项丢弃。
"""

from core.tools.utils.login_forward import (
    Allowlist,
    build_allowlist,
    parse_login_forward,
    parse_user_token,
    strip_ctrl,
    target_in_allowlist,
)

SCHEMA_WITH_EXCHANGE = {
    "openapi": "3.0.0",
    "servers": [{"url": "https://api.example.com/v1"}],
    "paths": {
        "/login": {
            "post": {
                "x-login-exchange": {
                    "userToken": {"in": "cookie", "name": "session"},
                    "forward": "all",
                    "capture": [
                        {"type": "set-cookie", "name": "sid", "replay": "sid"},
                        {"type": "header", "name": "x-auth"},
                    ],
                }
            }
        },
        "/data": {"get": {"operationId": "listData"}},
    },
}

SCHEMA_WITH_ROOT = {
    "openapi": "3.0.0",
    "servers": [{"url": "https://api.example.com/v1"}],
    "x-login-forward": {
        "userToken": {"in": "header", "name": "Authorization"},
        "forward": "all",
    },
    "paths": {"/data": {"get": {"operationId": "listData"}}},
}


def test_parse_root_forward():
    decls = parse_login_forward(SCHEMA_WITH_ROOT)
    assert len(decls) == 1
    d = decls[0]
    assert d.source == "x-login-forward"
    assert d.user_token_in == "header"
    assert d.user_token_name == "Authorization"
    assert d.forward == "all"


def test_parse_exchange_and_captures():
    decls = parse_login_forward(SCHEMA_WITH_EXCHANGE)
    exchange = [d for d in decls if d.source == "x-login-exchange"]
    assert len(exchange) == 1
    d = exchange[0]
    assert d.user_token_in == "cookie"
    assert d.user_token_name == "session"
    assert len(d.captures) == 2
    assert d.captures[0].kind == "set-cookie"
    assert d.captures[0].replay == "sid"
    assert d.captures[1].kind == "header"


def test_user_token_required_and_format():
    assert parse_user_token({}) is None
    assert parse_user_token({"userToken": {"name": "session"}}) is None  # 缺 in
    assert parse_user_token({"userToken": {"in": "body", "name": "session"}}) is None  # 非 cookie/header
    assert parse_user_token({"userToken": {"in": "cookie"}}) is None  # 缺 name
    assert parse_user_token({"userToken": {"in": "cookie", "name": "session"}}) == ("cookie", "session")


def test_forward_default_all():
    decls = parse_login_forward(
        {
            "openapi": "3.0.0",
            "servers": [{"url": "https://api.example.com"}],
            "x-login-forward": {"userToken": {"in": "cookie", "name": "sid"}},
            "paths": {},
        }
    )
    assert decls[0].forward == "all"


def test_strip_ctrl():
    assert strip_ctrl("a\r\nb\x00c") == "abc"
    assert strip_ctrl("\r\n") == ""
    assert strip_ctrl(123) == ""


def test_allowlist_servers_only_https():
    a = build_allowlist(
        {
            "servers": [
                {"url": "https://api.example.com/v1"},
                {"url": "http://insecure.example.com"},
                {"url": "https://api.example.com:8443"},
            ]
        }
    )
    hosts = a.hosts
    assert "https://api.example.com:443" in hosts
    assert "https://api.example.com:8443" in hosts
    # http 主机被排除
    assert not any("insecure.example.com" in h for h in hosts)


def test_target_in_allowlist():
    a = Allowlist(hosts=["https://api.example.com:443"])
    assert target_in_allowlist("https://api.example.com/v1/data", a)
    assert not target_in_allowlist("https://api.example.com:8443/x", a)  # 端口不一致
    assert not target_in_allowlist("http://api.example.com/x", a)  # 非 https
    assert not target_in_allowlist("https://evil.example.com/x", a)  # 主机不一致


def test_exchange_address_not_in_allowlist():
    schema = {
        "servers": [{"url": "https://api.example.com/v1"}],
        "paths": {
            "/login": {
                "post": {
                    "x-login-exchange": {"userToken": {"in": "cookie", "name": "sid"}},
                    # 交换地址本身由 servers 之外的字段声明，这里模拟不在 servers
                }
            }
        },
    }
    a = build_allowlist(schema)
    # 业务名单只含 servers 主机，不含 /login 这类交换路径
    assert a.hosts == ["https://api.example.com:443"]