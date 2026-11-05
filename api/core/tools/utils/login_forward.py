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
    path: str | None = None  # body 类规则取值路径（如 ``$.access_token``）
    replay: dict[str, Any] | None = None  # 回放去向：``{in, name, template?}``
    expires_path: str | None = None  # body 类规则的寿命字段路径（``$.expires_in``）


@dataclass
class LoginForwardDeclaration:
    """一份完整登录态转发声明（同一份 schema 的 ``x-login-forward`` 或某操作）。"""

    source: str  # "x-login-forward"（根）| "x-login-exchange"（某操作）
    user_token_in: str  # "cookie" | "header"
    user_token_name: str
    # ``userToken.source`` 可选：把「从浏览器/console 请求侧取值」与「向目标站发送」
    # 解耦（典型：浏览器只有 sso.jd.com，目标站要求名为 ssa.ticket、值同）。
    # 缺省 = 未配置该能力，行为与改造前逐字节一致（取、发同名同向）。
    user_token_source_in: str = ""
    user_token_source_name: str = ""
    forward: str | dict[str, list[str]] = "all"
    captures: list[CaptureRule] = field(default_factory=list)
    # 交换接口的相对路径与方法（仅 x-login-exchange；供构造完整交换地址）
    path: str = ""
    method: str = "post"
    # 交换请求的静态 JSON body（仅 x-login-exchange）。交换接口常要求固定入参
    # （例如门户交换需要 ``{"url": ..., "userType": 1}``），这些值来自 schema
    # 声明而非模型参数，因此按字面量原样发出。
    body: dict[str, Any] | None = None

    @property
    def source_user_token_in(self) -> str:
        """从请求侧取 userToken 值的位置（cookie/header）；未配 ``source`` 时回落 ``user_token_in``。"""
        return self.user_token_source_in or self.user_token_in

    @property
    def source_user_token_name(self) -> str:
        """从请求侧取 userToken 值的键名；未配 ``source`` 时回落 ``user_token_name``。"""
        return self.user_token_source_name or self.user_token_name

    @property
    def forward_all(self) -> bool:
        """是否全量转发（``forward: all`` 或缺省）。"""
        return self.forward == "all"

    @property
    def forward_cookie_names(self) -> set[str] | None:
        """声明的 cookie 名单（小写）；``None`` 表示不限制（all）。"""
        if isinstance(self.forward, dict) and "cookies" in self.forward:
            return {c.lower() for c in self.forward["cookies"]}
        return None

    @property
    def forward_header_names(self) -> set[str] | None:
        """声明的 header 名单（小写）；``None`` 表示不限制（all）。"""
        if isinstance(self.forward, dict) and "headers" in self.forward:
            return {h.lower() for h in self.forward["headers"]}
        return None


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
    - ``forward_declaration``：schema 根上的 ``x-login-forward``（无单位调用时可为 None）；
    - ``exchange_declaration``：schema 内某条 path 上的 ``x-login-exchange``（无交换接口
      时可为 None）；两条声明可**同时**存在（同 schema 双轨）。
    - ``allowlist``：业务出站允许名单。
    - ``tool_key``：登录态键名三元组里的 tool 槽位（provider_id + tool_name 拼接）。
    """

    tenant_id: str
    user_id: str
    actor_type: str
    session_id: str
    user_token: str
    allowlist: Allowlist
    forward_declaration: LoginForwardDeclaration | None = None
    exchange_declaration: LoginForwardDeclaration | None = None
    tool_key: str = ""
    # 交换操作地址（仅存在 exchange_declaration 时非空；独立 SSRF 检查，不进业务名单）
    exchange_url: str = ""
    exchange_method: str = "post"
    # 工具配置默认有效期（秒），PRD §6 第 4 顺位；未配置时用模块常量兜底。
    # None = 不兜底（单行两步 preview 专用：保留"无自然寿命"原始事实，
    # 由授权确认阶段按用户 policy 兜底）；0 维持历史 1h 兜底（运行时 replay 既有行为）。
    default_ttl_seconds: int | None = 0
    # B2 run 归属（instance/generation）：回调时为本次 tool call 绑定的 runtime instance，
    # 由 `_authenticate_runner_outbound` 在 middleware 阶段完成归属核对，此处仅留审计痕迹。
    runner_instance_id: str = ""
    runner_generation: int = 0

    @property
    def declaration(self) -> LoginForwardDeclaration | None:
        """**兼容别名**：供旧用方拿一份 declaration。语义等价「本次调用该用哪条
        userToken 声明」——交换声明优先（交换流程本身就是「拿 userToken 去换」），
        无交换声明时退回同域直传声明。
        """
        return self.exchange_declaration or self.forward_declaration


def strip_ctrl(value: str) -> str:
    """剥离 CR/LF 及控制字符；剥离后为空或包含非法字符即返回空串由调用方丢弃。"""
    if not isinstance(value, str):
        return ""
    return _CTRL_RE.sub("", value)


def _parse_forward(raw: Any) -> str | dict[str, list[str]]:
    """解析 forward 声明：``"all"``（默认）或 ``{"cookies": [...], "headers": [...]}``。

    - 字符串：仅 ``"all"`` 有效；其余按默认处理（向后兼容旧 schema 的单个 cookie 名写法，
      该写法已废弃，统一按 ``all`` 对待）。
    - 映射：取 ``cookies`` / ``headers`` 两个键，值必须是字符串列表；其余键忽略。
    - 其他类型或缺省：``"all"``。
    """
    if isinstance(raw, str):
        v = strip_ctrl(raw)
        return v if v == "all" else "all"
    if isinstance(raw, dict):
        result: dict[str, list[str]] = {}
        cookies = raw.get("cookies")
        if isinstance(cookies, list):
            result["cookies"] = [strip_ctrl(str(c)) for c in cookies if strip_ctrl(str(c))]
        headers = raw.get("headers")
        if isinstance(headers, list):
            result["headers"] = [strip_ctrl(str(h)) for h in headers if strip_ctrl(str(h))]
        if result:
            return result
    return "all"


def _parse_captures(raw: Any) -> list[CaptureRule]:
    if not isinstance(raw, list):
        return []
    rules: list[CaptureRule] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        kind = strip_ctrl(str(item.get("type", item.get("from", item.get("in", "")))))
        if kind not in {"set-cookie", "header", "body"}:
            continue
        name = strip_ctrl(str(item.get("name", ""))) or None
        path = strip_ctrl(str(item.get("path", ""))) or None
        expires_path = strip_ctrl(str(item.get("expiresPath", ""))) or None
        replay_raw = item.get("replay")
        replay: dict[str, Any] | None = None
        if isinstance(replay_raw, dict):
            rep_in = strip_ctrl(str(replay_raw.get("in", "")))
            rep_name = strip_ctrl(str(replay_raw.get("name", "")))
            rep_tmpl = strip_ctrl(str(replay_raw.get("template", ""))) or None
            if rep_in in {"cookie", "header"} and rep_name:
                replay = {"in": rep_in, "name": rep_name, **({"template": rep_tmpl} if rep_tmpl else {})}
        rules.append(CaptureRule(kind=kind, name=name, path=path, replay=replay, expires_path=expires_path))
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


def parse_user_token_source(decl: dict[str, Any]) -> tuple[str, str] | None:
    """可选 ``userToken.source``：把「从浏览器/console 请求侧取值」与「向目标站发送」
    解耦。形态 ``{"in": "cookie"|"header", "name": "..."}``。

    缺失、非 dict 或字段非法一律返回 None —— 声明方把 ``user_token_source_*`` 置空，
    运行时经 property 回落与 ``userToken`` 同名同向，向后兼容逐字节。
    """
    ut = decl.get("userToken")
    if not isinstance(ut, dict):
        return None
    raw = ut.get("source")
    if not isinstance(raw, dict):
        return None
    loc = strip_ctrl(str(raw.get("in", "")))
    if loc not in {"cookie", "header"}:
        return None
    name = strip_ctrl(str(raw.get("name", "")))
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
    ut_source = parse_user_token_source(raw)
    body = raw.get("body")
    return LoginForwardDeclaration(
        source="x-login-exchange",
        user_token_in=ut[0],
        user_token_name=ut[1],
        user_token_source_in=ut_source[0] if ut_source else "",
        user_token_source_name=ut_source[1] if ut_source else "",
        forward=_parse_forward(raw.get("forward")),
        captures=_parse_captures(raw.get("capture")),
        body=dict(body) if isinstance(body, dict) else None,
    )


def parse_x_login_forward(schema_root: dict[str, Any]) -> LoginForwardDeclaration | None:
    """解析 schema 根上的 ``x-login-forward``（同域直传声明）。"""
    raw = schema_root.get("x-login-forward")
    if not isinstance(raw, dict):
        return None
    ut = parse_user_token(raw)
    if ut is None:
        return None
    ut_source = parse_user_token_source(raw)
    return LoginForwardDeclaration(
        source="x-login-forward",
        user_token_in=ut[0],
        user_token_name=ut[1],
        user_token_source_in=ut_source[0] if ut_source else "",
        user_token_source_name=ut_source[1] if ut_source else "",
        forward=_parse_forward(raw.get("forward")),
        captures=_parse_captures(raw.get("capture")),
    )


def parse_root_x_login_exchange(schema_root: dict[str, Any]) -> LoginForwardDeclaration | None:
    """解析 schema 根上的 ``x-login-exchange``（推荐形态）。

    根级形态把「用户凭证怎么换、dauth 之类的登录态怎么抓」声明为整份 schema 的
    身份件事——交互接口本身就不再需要出现在 ``paths`` 里（如果还残留，``parser``
    会通过 ``ApiBasedToolSchemaParser`` 的隐藏逻辑自动剔除，但同域业务接口由
    ``x-login-exchange.capture`` 决定回放，因此**同一份 schema 不应同时具备根级
    ``x-login-forward`` 与根级 ``x-login-exchange``**：前者是仅直传 userToken 的
    纯同域场景，后者则包含交换流程；两者 userToken 可共名共存——本函数单解析，
    不介入策略判定）。
    """
    raw = schema_root.get("x-login-exchange")
    if not isinstance(raw, dict):
        return None
    ut = parse_user_token(raw)
    if ut is None:
        return None
    path = strip_ctrl(str(raw.get("path", "")))
    if not path:
        return None
    method = strip_ctrl(str(raw.get("method", "post"))).lower() or "post"
    if method not in {"get", "post", "put", "delete", "patch", "head", "options", "trace"}:
        return None
    ut_source = parse_user_token_source(raw)
    body = raw.get("body")
    return LoginForwardDeclaration(
        source="x-login-exchange",
        user_token_in=ut[0],
        user_token_name=ut[1],
        user_token_source_in=ut_source[0] if ut_source else "",
        user_token_source_name=ut_source[1] if ut_source else "",
        forward=_parse_forward(raw.get("forward")),
        captures=_parse_captures(raw.get("capture")),
        body=dict(body) if isinstance(body, dict) else None,
        path=path,
        method=method,
    )


def parse_login_forward(schema_root: dict[str, Any]) -> list[LoginForwardDeclaration]:
    """解析整份 schema：根声明（``x-login-forward`` / ``x-login-exchange``）+ 各操作上
    ``x-login-exchange`` 声明（路径级，向后兼容存量 schema）。

    列表元素顺序固定：``forward`` 根声明 → ``exchange`` 根声明 → ``exchange`` path 级
    声明。消费侧（``_attach_login_forward_context``）按 source 各自取第一个非空项，
    与顺序无关。
    """
    declarations: list[LoginForwardDeclaration] = []
    root_forward = parse_x_login_forward(schema_root)
    if root_forward is not None:
        declarations.append(root_forward)
    root_exchange = parse_root_x_login_exchange(schema_root)
    if root_exchange is not None:
        declarations.append(root_exchange)
    for path_str, path_item in schema_root.get("paths", {}).items():
        if not isinstance(path_item, dict):
            continue
        for method in ("get", "post", "put", "delete", "patch", "head", "options", "trace"):
            operation = path_item.get(method)
            if not isinstance(operation, dict):
                continue
            decl = parse_x_login_exchange(operation)
            if decl is not None:
                decl.source = "x-login-exchange"
                decl.path = str(path_str)
                decl.method = method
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
