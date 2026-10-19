"""登录态转发出站 — schema 声明解析、白名单计算与上下文。

本模块是 TRD §1 / 契约 §4.3 的解析 Source of Truth，纯粹（无 Flask / 无 Redis / 无
I/O），供上传/snapshot 时校验与出站时使用：

- ``parse_login_forward(schema_root)`` 从 OpenAPI 根读 ``x-login-forward``（同域直传
  声明）与各操作上的 ``x-login-exchange``（登录交换声明）。
- 校验 ``userToken`` 必填与格式（``in`` ∈ {cookie, header}、``name`` 非空字符串）。
- 解析 ``forward``（默认 ``all``）、``capture`` 各条目（``set-cookie``/``header``/
  ``body`` + ``replay``）。
- 计算「允许名单」：仅由 ``servers`` 主机构成，https 且协议/主机/端口一致；交换
  操作地址**不并入业务名单**（只在交换阶段允许，单独 SSRF 检查，见 TRD B3）。
- 值清洗：CR/LF/控制字符剥离，非法项丢弃。
"""

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


@dataclass
class CaptureRule:
    """一条 capture 声明：从交换响应里沉淀登录态。"""

    kind: str  # "set-cookie" | "header" | "body"
    name: str | None = None
    path: str | None = None  # body 类规则取值路径（expiresPath 等）
    replay: str | None = None  # 回放去向（set-cookie 时为 Set-Cookie 名等）


@dataclass
class LoginForwardDeclaration:
    """一份完整登录态转发声明（同一份 schema 的 ``x-login-forward`` 或某操作）。"""

    source: str  # "x-login-forward"（根）| "x-login-exchange"（某操作）
    user_token_in: str  # "cookie" | "header"
    user_token_name: str
    forward: str = "all"
    captures: list[CaptureRule] = field(default_factory=list)


@dataclass
class Allowlist:
    """业务出站允许名单（仅 ``servers`` 主机、https、协议/主机/端口一致）。"""

    hosts: list[str] = field(default_factory=list)  # (scheme, host, port) 规范化元组字符串


@dataclass
class LoginForwardContext:
    """一次工具调用的登录态转发上下文（request-scoped，仅 ``ApiTool`` 用）。

    由工具回调 actor 核对通过后构造，经 ``_tool_call`` 挂到 ``ApiTool`` 实例私有
    属性（TRD D1），不进入 ``ToolRuntime`` 公共结构。字段：

    - ``tenant_id`` / ``user_id`` / ``actor_type``：会话真实操作者（actor 核对结果）。
    - ``session_id``：服务端生成的会话 id（非模型/tool 参数指定）。
    - ``user_token``：本次运行 userToken（不在模型可见字段、不落日志）。
    - ``declaration``：该工具的 ``LoginForwardDeclaration``（解析产物）。
    - ``allowlist``：业务出站允许名单。
    - ``tool_key``：登录态键名三元组里的 tool 槽位（provider_id + tool_name 拼接）。
    """

    tenant_id: str
    user_id: str
    actor_type: str
    session_id: str
    user_token: str
    declaration: LoginForwardDeclaration
    allowlist: Allowlist
    tool_key: str = ""


def strip_ctrl(value: str) -> str:
    """剥离 CR/LF 及控制字符；剥离后为空或包含非法字符即返回空串由调用方丢弃。"""
    if not isinstance(value, str):
        return ""
    return _CTRL_RE.sub("", value)


def _parse_forward(raw: Any) -> str:
    if isinstance(raw, str):
        v = strip_ctrl(raw)
        return v if v else "all"
    return "all"


def _parse_captures(raw: Any) -> list[CaptureRule]:
    if not isinstance(raw, list):
        return []
    rules: list[CaptureRule] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = strip_ctrl(str(item.get("type", item.get("in", ""))))
        if kind not in {"set-cookie", "header", "body"}:
            continue
        name = strip_ctrl(str(item.get("name", ""))) or None
        path = strip_ctrl(str(item.get("path", ""))) or None
        replay = strip_ctrl(str(item.get("replay", ""))) or None
        rules.append(CaptureRule(kind=kind, name=name, path=path, replay=replay))
    return rules


def parse_user_token(decl: dict[str, Any]) -> tuple[str, str] | None:
    """校验并返回 ``(userToken.in, userToken.name)``；不合法返回 None。"""
    ut = decl.get("userToken")
    if not isinstance(ut, dict):
        return None
    loc = strip_ctrl(str(ut.get("in", "")))
    if loc not in {"cookie", "header"}:
        return None
    name = strip_ctrl(str(ut.get("name", "")))
    if not name:
        return None
    return loc, name


def parse_x_login_exchange(operation: dict[str, Any]) -> LoginForwardDeclaration | None:
    """解析单个操作上的 ``x-login-exchange`` 声明。"""
    raw = operation.get("x-login-exchange")
    if not isinstance(raw, dict):
        return None
    ut = parse_user_token(raw)
    if ut is None:
        return None
    return LoginForwardDeclaration(
        source="x-login-exchange",
        user_token_in=ut[0],
        user_token_name=ut[1],
        forward=_parse_forward(raw.get("forward")),
        captures=_parse_captures(raw.get("capture")),
    )


def parse_x_login_forward(schema_root: dict[str, Any]) -> LoginForwardDeclaration | None:
    """解析 schema 根上的 ``x-login-forward``（同域直传声明）。"""
    raw = schema_root.get("x-login-forward")
    if not isinstance(raw, dict):
        return None
    ut = parse_user_token(raw)
    if ut is None:
        return None
    return LoginForwardDeclaration(
        source="x-login-forward",
        user_token_in=ut[0],
        user_token_name=ut[1],
        forward=_parse_forward(raw.get("forward")),
        captures=_parse_captures(raw.get("capture")),
    )


def parse_login_forward(schema_root: dict[str, Any]) -> list[LoginForwardDeclaration]:
    """解析整份 schema：根声明（如有）+ 各操作上 exchange 声明（顺序不保证稳定）。"""
    declarations: list[LoginForwardDeclaration] = []
    root_decl = parse_x_login_forward(schema_root)
    if root_decl is not None:
        declarations.append(root_decl)
    for path_item in schema_root.get("paths", {}).values():
        if not isinstance(path_item, dict):
            continue
        for method in ("get", "post", "put", "delete", "patch", "head", "options", "trace"):
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue
            decl = parse_x_login_exchange(operation)
            if decl is not None:
                decl.source = "x-login-exchange"
                declarations.append(decl)
    return declarations


def _normalize_server_host(url: str) -> tuple[str, str, str] | None:
    """返回规范化 ``(scheme, host, port)``；非 https 或解析失败返回 None。"""
    u = urlparse(url)
    if u.scheme != "https":
        return None
    host = strip_ctrl(u.hostname or "")
    if not host:
        return None
    port = str(u.port or 443)
    return u.scheme, host, port


def allowed_hosts_from_servers(schema_root: dict[str, Any]) -> list[str]:
    """从 ``servers`` 计算业务出站允许名单（仅 https、协议/主机/端口一致）。"""
    hosts: list[str] = []
    seen: set[str] = set()
    for server in schema_root.get("servers", []):
        if not isinstance(server, dict):
            continue
        url = strip_ctrl(str(server.get("url", "")))
        if not url:
            continue
        norm = _normalize_server_host(url)
        if norm is None:
            continue
        key = f"{norm[0]}://{norm[1]}:{norm[2]}"
        if key not in seen:
            seen.add(key)
            hosts.append(key)
    return hosts


def build_allowlist(schema_root: dict[str, Any]) -> Allowlist:
    """业务出站允许名单（仅由 ``servers`` 构成，交换地址不并入）。"""
    return Allowlist(hosts=allowed_hosts_from_servers(schema_root))


def target_in_allowlist(url: str, allowlist: Allowlist) -> bool:
    """判断目标地址是否在允许名单内（协议/主机/端口一致且 https）。"""
    norm = _normalize_server_host(url)
    if norm is None:
        return False
    return f"{norm[0]}://{norm[1]}:{norm[2]}" in allowlist.hosts