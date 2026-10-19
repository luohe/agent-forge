"""登录态转发出站 — 登录工具的出站 HTTP 执行（注入 + SSRF + 受控跳转 + 重试）。

本模块是 TRD §5 出站注入链的 Source of Truth。仅在登录态转发上下文存在
（``ApiTool._login_forward_ctx`` 非空，即该工具 schema 声明了 ``x-login-forward`` /
``x-login-exchange`` 且 actor 核对已通过）时被 ``ApiTool.do_http_request`` 调用；
无上下文时走原有通用出站路径，本模块不生效。

职责边界（对照安全阻塞项）：
- B4：出站强制要求 ``is_ssrf_proxy_configured()`` 为真，否则拒绝（无直接回退）。
- B3：目标地址必须命中「业务允许名单」（仅 ``servers`` 主机、https、协议/主机/端口
  一致），交换地址不并入该名单。
- 注入：把入站捕获的 userToken 作为 cookie/header 回放，并剥离会话内发起的 cookie。
- 受控跳转：``follow_redirects=False``，逐跳复核允许名单，并捕获跳转响应里的
  Set-Cookie/Header 以沉淀登录态（不落 PG、不落日志）。
- 重试：仅对 401/403/传输错误重试，最多 ``LOGIN_FORWARD_MAX_RETRIES``（默认 3），
  指数退避，命中 Squid SSRF 拒绝时直接抛出不重试。
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from core.helper import ssrf_proxy
from core.tools.errors import ToolInvokeError, ToolSSRFError

from .login_forward import CaptureRule, LoginForwardContext, target_in_allowlist

logger = logging.getLogger(__name__)

LOGIN_FORWARD_MAX_RETRIES = 3
_BACKOFF_FACTOR = 0.5
_RETRY_STATUS = (401, 403)
_SSRF_BLOCKED_SIGNAL = ("squid",)

# 会话内发起的、禁止出站回放的 cookie 名（大小写不敏感）。
_SESSION_COOKIE_NAMES = frozenset(
    {name.lower() for name in ("sid", "session", "sessionid", "jsessionid", "phpsessid", "connect.sid")}
)


def _is_squid_block(response: httpx.Response) -> bool:
    server = response.headers.get("server", "").lower()
    via = response.headers.get("via", "").lower()
    return any(sig in server or sig in via for sig in _SSRF_BLOCKED_SIGNAL)


def _apply_captures(response: httpx.Response, captures: list[CaptureRule], sink: dict[str, dict[str, str]]) -> None:
    """按 capture 规则从交换/跳转响应中沉淀登录态到 ``sink``（cookie/header/body）。"""
    for rule in captures:
        kind = rule.kind
        name = (rule.name or "").lower()
        if kind == "set-cookie":
            for raw in response.headers.get_list("set-cookie"):
                # 取首个分号前片段作为 cookie 名。
                cookie_name = raw.split(";", 1)[0].split("=", 1)[0].strip().lower()
                if rule.replay is None or cookie_name == (rule.replay or "").lower():
                    sink.setdefault("cookie", {})[cookie_name] = raw.split(";", 1)[0].strip()
        elif kind == "header":
            if name:
                value = response.headers.get(name)
                if value:
                    sink.setdefault("header", {})[name] = value
        elif kind == "body" and rule.path:
            try:
                payload = response.json()
                value = payload
                for seg in (rule.path or "").split("."):
                    if isinstance(value, dict):
                        value = value.get(seg)
                    else:
                        value = None
                        break
                if value is not None:
                    sink.setdefault("body", {})[rule.path] = str(value)
            except (ValueError, TypeError):
                # 交换响应非 JSON 或路径点取值失败：该 body 规则无值，跳过。
                logger.debug("login-forward body capture skipped for path %r", rule.path)


def _inject_login_state(
    ctx: LoginForwardContext,
    headers: dict[str, Any],
    cookies: dict[str, Any],
    captured: dict[str, dict[str, str]],
) -> None:
    """把 userToken 与已沉淀登录态回放进出站请求，并剥离会话内发起 cookie。"""
    dl = ctx.declaration
    if dl.user_token_in == "cookie":
        cookies[dl.user_token_name] = ctx.user_token
    elif dl.user_token_in == "header":
        headers[dl.user_token_name] = ctx.user_token

    # 剥离会话内发起的会话 cookie（防把请求方本身会话带出站），但保留 userToken
    # 自身复用名（若 userToken 恰好与某会话 cookie 同名，注入值优先）。
    protected = (dl.user_token_name or "").lower() if dl.user_token_in == "cookie" else ""
    for name in list(cookies.keys()):
        if name.lower() in _SESSION_COOKIE_NAMES and name.lower() != protected:
            cookies.pop(name, None)

    # 回放跳转/交换阶段沉淀的登录态。
    for kind, mapping in captured.items():
        if kind == "cookie":
            cookies.update(mapping)
        elif kind == "header":
            headers.update(mapping)
        # body 类型仅在交换阶段有意义，出站不回放 request body，忽略。


def perform_login_forward_request(
    ctx: LoginForwardContext,
    *,
    url: str,
    method: str,
    headers: dict[str, Any],
    params: dict[str, Any],
    cookies: dict[str, Any],
    body: Any,
    files: list[Any],
) -> httpx.Response:
    """执行一次登录工具出站请求：注入 → SSRF 守卫 → 受控跳转 → 重试。

    返回最终 ``httpx.Response``；业务失败（401/403 重试耗尽）或 SSRF/允许名单拒绝
    抛出 ``ToolInvokeError`` / ``ToolSSRFError``。
    """
    if not ssrf_proxy.is_ssrf_proxy_configured():
        raise ToolInvokeError("login-state forward requires a configured SSRF proxy; aborting outbound call")

    if not target_in_allowlist(url, ctx.allowlist):
        raise ToolInvokeError("login-state forward target is not in the business allowlist")

    captured: dict[str, dict[str, str]] = {}
    _inject_login_state(ctx, headers, cookies, captured)

    method_lc = method.lower()
    client = ssrf_proxy._get_ssrf_client(True)

    current_url = url
    hops = 0
    max_hops = 5
    retries = 0

    while True:
        # 每跳复核允许名单（受控跳转，防跳转到名单外地址）。
        if not target_in_allowlist(current_url, ctx.allowlist):
            raise ToolInvokeError("login-state forward redirect left the business allowlist")

        try:
            request = client.build_request(
                method=method_lc,
                url=current_url,
                params=params,
                headers=headers,
                cookies=cookies,
                data=body,
                files=files,
            )
            response = client.send(request, follow_redirects=False)
        except httpx.RequestError as exc:
            if retries >= LOGIN_FORWARD_MAX_RETRIES:
                raise ToolInvokeError(f"login-state forward transport failed after retries: {exc}") from exc
            retries += 1
            time.sleep(_BACKOFF_FACTOR * (2 ** (retries - 1)))
            continue

        # Squid SSRF 拒绝：不重试，直接抛出。
        if response.status_code in _RETRY_STATUS and _is_squid_block(response):
            response.close()
            raise ToolSSRFError(
                f"Access to '{current_url}' was blocked by SSRF protection (login-state forward)."
            )

        # 业务 401/403：受控重试（退避上限内），耗尽后抛出。
        if response.status_code in _RETRY_STATUS:
            response.close()
            if retries < LOGIN_FORWARD_MAX_RETRIES:
                retries += 1
                time.sleep(_BACKOFF_FACTOR * (2 ** (retries - 1)))
                continue
            raise ToolInvokeError(
                f"login-state forward received {response.status_code} after retries (URL {current_url})"
            )

        # 跳转：受控逐跳，沉淀 Set-Cookie/Header。
        if response.status_code in (301, 302, 303, 307, 308) or response.has_redirect_location:
            location = response.headers.get("location")
            if location and hops < max_hops:
                _apply_captures(response, ctx.declaration.captures, captured)
                _inject_login_state(ctx, headers, cookies, captured)
                current_url = str(httpx.URL(current_url).join(location))
                response.close()
                hops += 1
                continue
            response.close()
            raise ToolInvokeError("login-state forward redirect exceeded the maximum hop limit")

        return response