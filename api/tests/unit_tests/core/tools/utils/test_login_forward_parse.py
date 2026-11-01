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
                        {"type": "set-cookie", "name": "sid", "replay": {"in": "cookie", "name": "sid"}},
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
    assert d.captures[0].replay == {"in": "cookie", "name": "sid"}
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
    assert strip_ctrl(123) == ""  # type: ignore[arg-type]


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


def test_exchange_body_literal_parsed():
    """``x-login-exchange.body`` 是交换请求的静态 JSON body。

    Exchange 接口常要求固定入参（如 portal 需要 ``{"url", "userType"}``），这些值
    来自 schema 声明而非模型参数，必须按字面量原样发出。"""
    schema = {
        "openapi": "3.0.0",
        "servers": [{"url": "https://api.example.com"}],
        "paths": {
            "/sso": {
                "post": {
                    "x-login-exchange": {
                        "userToken": {"in": "cookie", "name": "sid"},
                        "body": {"url": "https://example.com/app", "userType": 1},
                        "capture": [{"type": "set-cookie", "name": "dauth"}],
                    }
                }
            }
        },
    }
    decls = parse_login_forward(schema)
    exch = next(d for d in decls if d.source == "x-login-exchange")
    assert exch.body == {"url": "https://example.com/app", "userType": 1}


def test_exchange_body_absent_defaults_to_none():
    """未声明 ``body`` 时为 ``None``，交换请求按无 body 发送。"""
    decls = parse_login_forward(SCHEMA_WITH_EXCHANGE)
    exch = next(d for d in decls if d.source == "x-login-exchange")
    assert exch.body is None


def test_exchange_operation_hidden_from_model_tool_list():
    """PRD §4.3 / TRD 阶段 3 ⑦：``x-login-exchange`` 不得出现在模型可见工具列表。

    ``ApiBasedToolSchemaParser`` 产出的 ``ApiToolBundle`` 是模型可见工具的唯一
    来源；带 ``x-login-exchange`` 的操作必须在解析阶段就被跳过。
    """
    from core.tools.utils.parser import ApiBasedToolSchemaParser

    schema = {**SCHEMA_WITH_EXCHANGE, "info": {"title": "t", "description": "d", "version": "1.0.0"}}
    bundles = ApiBasedToolSchemaParser.parse_openapi_to_tool_bundle(schema)
    operation_ids = {b.operation_id for b in bundles}
    # 普通业务操作保留
    assert "listData" in operation_ids
    # 交换操作（无 operationId，按 $path_$method 生成会是 login_post）被剔除
    assert not any("login" in str(oid).lower() for oid in operation_ids)
    # 交换路径也不在 server_url 里出现
    assert not any("/login" in b.server_url for b in bundles)


# ─────── 根级 x-login-exchange（推荐形态）───────

SCHEMA_ROOT_EXCHANGE = {
    "openapi": "3.0.0",
    "info": {"title": "t", "description": "d", "version": "1.0.0"},
    "servers": [{"url": "https://portal.example.com"}],
    "x-login-exchange": {
        "path": "/account/jd/ticket/sso",
        "method": "post",
        "userToken": {"in": "cookie", "name": "ssa.ticket"},
        "forward": "all",
        "body": {"url": "https://portal.example.com/app/", "userType": 1},
        "capture": [
            {
                "type": "set-cookie",
                "name": "dauth",
                "replay": {"in": "cookie", "name": "dauth"},
            }
        ],
    },
    "paths": {
        "/transporterAdmin/query/baseInfo": {
            "get": {"operationId": "getBaseInfo", "responses": {"200": {"description": "OK"}}}
        }
    },
}


def test_root_exchange_parsed_with_path_and_method():
    """根级形态把交换接口声明为 schema 级配置：``path``/``method`` 必须从根级读。"""
    decls = parse_login_forward(SCHEMA_ROOT_EXCHANGE)
    assert len(decls) == 1
    d = decls[0]
    assert d.source == "x-login-exchange"
    assert d.user_token_in == "cookie"
    assert d.user_token_name == "ssa.ticket"
    assert d.path == "/account/jd/ticket/sso"
    assert d.method == "post"
    assert d.body == {"url": "https://portal.example.com/app/", "userType": 1}
    assert len(d.captures) == 1
    assert d.captures[0].kind == "set-cookie"
    assert d.captures[0].name == "dauth"


def test_root_exchange_requires_path():
    """没写 ``path`` 的根级交换声明不成立——交换地址无从拼接。"""
    schema = {**SCHEMA_ROOT_EXCHANGE, "x-login-exchange": {"userToken": {"in": "cookie", "name": "t"}}}
    assert parse_login_forward(schema) == []


def test_root_exchange_requires_valid_method():
    schema = {
        **SCHEMA_ROOT_EXCHANGE,
        "x-login-exchange": {
            "path": "/sso",
            "method": "fetch",
            "userToken": {"in": "cookie", "name": "t"},
        },
    }
    assert parse_login_forward(schema) == []


def test_root_exchange_method_defaults_to_post():
    schema = {
        **SCHEMA_ROOT_EXCHANGE,
        "x-login-exchange": {"path": "/sso", "userToken": {"in": "cookie", "name": "t"}},
    }
    decls = parse_login_forward(schema)
    assert decls[0].method == "post"


def test_root_exchange_and_root_forward_coexist():
    """双轨：根级 ``x-login-forward`` 与根级 ``x-login-exchange`` 可同时声明。"""
    schema = {
        **SCHEMA_ROOT_EXCHANGE,
        "x-login-forward": {"userToken": {"in": "cookie", "name": "ssa.ticket"}},
    }
    decls = parse_login_forward(schema)
    sources = [d.source for d in decls]
    assert sources == ["x-login-forward", "x-login-exchange"]


def test_root_exchange_declaration_not_a_model_tool():
    """根级声明下，``paths`` 里只有业务接口，模型可见工具列表干净。"""
    from core.tools.utils.parser import ApiBasedToolSchemaParser

    bundles = ApiBasedToolSchemaParser.parse_openapi_to_tool_bundle(SCHEMA_ROOT_EXCHANGE)
    assert [b.operation_id for b in bundles] == ["getBaseInfo"]


def test_root_exchange_hides_lingering_operation_path():
    """若 schema 同时残留交换 operation，解析仍须把它从模型可见列表中剔除。"""
    from core.tools.utils.parser import ApiBasedToolSchemaParser

    schema = {
        **SCHEMA_ROOT_EXCHANGE,
        "paths": {
            **SCHEMA_ROOT_EXCHANGE["paths"],
            "/account/jd/ticket/sso": {
                "post": {"operationId": "exchangeJdTicket", "responses": {"200": {"description": "OK"}}}
            },
        },
    }
    bundles = ApiBasedToolSchemaParser.parse_openapi_to_tool_bundle(schema)
    assert [b.operation_id for b in bundles] == ["getBaseInfo"]


# ─────── userToken.source(取值↔发送解耦)───────


def test_user_token_source_parsed():
    """``userToken.source``:浏览器侧键名与目标站键名不同(典型:浏览器只有
    ``sso.jd.com`` 但目标站要求名为 ``ssa.ticket``、值同)——解析进
    ``user_token_source_*`` 字段,发送侧字段保持声明原值。"""
    decls = parse_login_forward(
        {
            **SCHEMA_ROOT_EXCHANGE,
            "x-login-exchange": {
                **SCHEMA_ROOT_EXCHANGE["x-login-exchange"],
                "userToken": {
                    "in": "cookie",
                    "name": "ssa.ticket",
                    "source": {"in": "cookie", "name": "sso.jd.com"},
                },
            },
        }
    )
    assert len(decls) == 1
    d = decls[0]
    assert d.user_token_in == "cookie"
    assert d.user_token_name == "ssa.ticket"
    assert d.user_token_source_in == "cookie"
    assert d.user_token_source_name == "sso.jd.com"
    assert d.source_user_token_in == "cookie"
    assert d.source_user_token_name == "sso.jd.com"


def test_user_token_source_defaults_to_same_name():
    """未配置 ``source`` 时取值回落与发送同名同向(与改造前行为逐字节一致)。"""
    decls = parse_login_forward(SCHEMA_ROOT_EXCHANGE)
    d = decls[0]
    assert d.user_token_source_in == ""
    assert d.user_token_source_name == ""
    assert d.source_user_token_in == d.user_token_in
    assert d.source_user_token_name == d.user_token_name


def test_user_token_source_invalid_ignored():
    """source 非法(非 dict / in 不在枚举 / 缺 name)整体忽略,回落同名同向。"""
    for bad_source in (None, "sso.jd.com", {"in": "body", "name": "x"}, {"in": "cookie"}, {"in": "header", "name": ""}):
        raw_ut: dict = {"in": "cookie", "name": "ssa.ticket"}
        if bad_source is not None:
            raw_ut["source"] = bad_source
        decls = parse_login_forward(
            {
                **SCHEMA_ROOT_EXCHANGE,
                "x-login-exchange": {**SCHEMA_ROOT_EXCHANGE["x-login-exchange"], "userToken": raw_ut},
            }
        )
        assert len(decls) == 1
        d = decls[0]
        assert d.source_user_token_in == "cookie"
        assert d.source_user_token_name == "ssa.ticket"


def test_user_token_source_header_source_variable():
    """来源与发送位置允许不同:取 cookie、发 header。"""
    decls = parse_login_forward(
        {
            **SCHEMA_ROOT_EXCHANGE,
            "x-login-exchange": {
                **SCHEMA_ROOT_EXCHANGE["x-login-exchange"],
                "userToken": {
                    "in": "header",
                    "name": "X-SSO-Ticket",
                    "source": {"in": "cookie", "name": "sso.jd.com"},
                },
            },
        }
    )
    d = decls[0]
    assert d.user_token_in == "header"
    assert d.source_user_token_in == "cookie"
    assert d.source_user_token_name == "sso.jd.com"
