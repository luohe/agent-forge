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
- 首回补交换：声明了交换接口、userToken 非空、且该域无可用登录态时，先调用交换
  接口把凭证落盘再回放出站（PRD §5 第 2/3 条），业务接口若只认交换回的数据则
  必须走这条。
- 重试：仅对 401/403/传输错误重试，最多 ``LOGIN_FORWARD_MAX_RETRIES``（默认 3），
  指数退避，命中 Squid SSRF 拒绝时直接抛出不重试；每次失败兜底至多交换一次。
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from core.helper import ssrf_proxy
from core.tools.errors import ToolInvokeError, ToolSSRFError

from .login_forward import CaptureRule, LoginForwardContext, strip_ctrl, target_in_allowlist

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


# ─────── 排查日志辅助（PRD §8：不落 userToken / cookie / header 原文，只落元数据）───────


def _proxy_route_summary() -> str:
    """描述出站客户端当前实际走哪种代理通道，便于区分「经 Squid」还是「直连」。"""
    if ssrf_proxy.dify_config.SSRF_PROXY_ALL_URL:
        return f"single:{ssrf_proxy.dify_config.SSRF_PROXY_ALL_URL}"
    http_url = ssrf_proxy.dify_config.SSRF_PROXY_HTTP_URL
    https_url = ssrf_proxy.dify_config.SSRF_PROXY_HTTPS_URL
    if http_url and https_url:
        return f"mounts:http={http_url},https={https_url}"
    return "direct"


def _describe_httpx_error(exc: httpx.RequestError) -> dict[str, Any]:
    """把 httpx 传输异常拆成可定位根因的字段。

    - kind：``ConnectTimeout`` / ``ReadTimeout`` / ``ConnectError`` / ``ProxyError`` / 其它，
      直接对应「冷连接慢」/「读慢」/「CONNECT 失败」/「Squid 拒绝」病理。
    - cause_type：httpx 内部常把真实底层错误（OSError / SSLError / ProxyError）挂在
      ``__cause__`` 上，仅打印外层 ``type(exc).__name__`` 会把 ConnectError 与 ProxyError
      混为一谈——排查 Squid 链路时必须索取到最内层。
    """
    cause = exc.__cause__
    cause_type = type(cause).__name__ if cause is not None else ""
    cause_msg = str(cause)[:200] if cause is not None else ""
    timeout_kind = ""
    if isinstance(exc, httpx.ConnectTimeout):
        timeout_kind = "connect"
    elif isinstance(exc, httpx.ReadTimeout):
        timeout_kind = "read"
    elif isinstance(exc, httpx.WriteTimeout):
        timeout_kind = "write"
    elif isinstance(exc, httpx.PoolTimeout):
        timeout_kind = "pool"
    return {
        "kind": timeout_kind or type(exc).__name__,
        "cause_type": cause_type,
        "cause_msg": cause_msg,
    }


def _injection_summary(cookies: dict[str, Any], headers: dict[str, Any]) -> str:
    """只记录注入的**键名**（PRD §8：不落登录态值原文）。

    下次定位「首跳因没带 dauth / sso.jd.com 而 302 到登录页」这种故障时，可以从键名
    直接判定是「login_state 缺失」还是「声明里没写这个 cookie」。值为空表示无注入。"""
    cookie_keys = sorted(k for k in cookies if k)[:20]
    header_keys = sorted(k for k in headers if k)[:20]
    return f"cookies={cookie_keys} headers={header_keys}"


def _apply_captures(response: httpx.Response, captures: list[CaptureRule], sink: dict[str, dict[str, str]]) -> None:
    """按 capture 规则从跳转响应里沉淀 Set-Cookie/Header 到 ``sink``。

    跳转响应只处理 ``set-cookie`` 与 ``header`` 两类（``body`` 仅在交换阶段有意义）。
    """
    for rule in captures:
        kind = rule.kind
        name = (rule.name or "").lower()
        if kind == "set-cookie":
            for raw in response.headers.get_list("set-cookie"):
                cookie_name = raw.split(";", 1)[0].split("=", 1)[0].strip().lower()
                if rule.name in (None, "", "*") or cookie_name == name:
                    sink.setdefault("cookie", {})[cookie_name] = raw.split(";", 1)[0].strip()
        elif kind == "header":
            if name and name != "*":
                value = response.headers.get(name)
                if value:
                    sink.setdefault("header", {})[name] = value


def _inject_login_state(
    ctx: LoginForwardContext,
    headers: dict[str, Any],
    cookies: dict[str, Any],
    captured: dict[str, dict[str, str]],
) -> None:
    """把 userToken 与已沉淀登录态回放进出站请求，并剥离会话内发起 cookie。

    双轨声明：根级 ``x-login-forward`` 与某条 path 上的 ``x-login-exchange`` 可共存。
    userToken 的注入以**交换声明**为准——交换本来就是拿 userToken 去换凭证；
    无交换声明时退回同域直传声明（根级 forward）。
    """
    dl = ctx.declaration
    if dl is None:
        return
    if dl.user_token_in == "cookie":
        cookies[dl.user_token_name] = ctx.user_token
    elif dl.user_token_in == "header":
        headers[dl.user_token_name] = ctx.user_token

    # 剥离会话内发起的会话 cookie（防把请求方本身会话带出站）。userToken 声明名
    # 若恰好与会话 cookie 同名则保留——注入值优先，且双轨时两条声明都要保护。
    protected = {
        d.user_token_name.lower()
        for d in (ctx.exchange_declaration, ctx.forward_declaration)
        if d is not None and d.user_token_in == "cookie" and d.user_token_name
    }
    for name in list(cookies.keys()):
        if name.lower() in _SESSION_COOKIE_NAMES and name.lower() not in protected:
            cookies.pop(name, None)

    # 回放跳转/交换阶段沉淀的登录态。
    for kind, mapping in captured.items():
        if kind == "cookie":
            cookies.update(mapping)
        elif kind == "header":
            headers.update(mapping)
        # body 类型仅在交换阶段有意义，出站不回放 request body，忽略。

    # 极简 sanitize（PRD 验收 11 的子集）：所有注入值统一剥除 CR/LF/控制字符，
    # 名字或值清洗后为空则丢弃该项。完整禁带清单为已知缺口，同源场景暂不补。
    for name in list(headers.keys()):
        clean_value = strip_ctrl(str(headers[name]))
        if not clean_value:
            headers.pop(name, None)
        else:
            headers[name] = clean_value
    for name in list(cookies.keys()):
        clean_value = strip_ctrl(str(cookies[name]))
        if not clean_value:
            cookies.pop(name, None)
        else:
            cookies[name] = clean_value


def _try_reexchange(
    ctx: LoginForwardContext,
    exchange_attempted: bool,
    target_host: str,
    target_path: str,
    headers: dict[str, Any],
    cookies: dict[str, Any],
) -> tuple[bool, Exception | None]:
    """失败兜底：本次调用内至多交换一次，成功后回放新凭证进出站请求。

    是否具备交换能力只看 ``exchange_url`` 与 ``userToken``——不看
    ``ctx.declaration.source``：只有根级 ``x-login-forward`` 声明时，交换接口的
    声明仍来自同一份 schema 的另一条 path，业务工具照样该能用它。

    返回 ``(exchange_attempted, failure)``：``failure`` 为本次交换失败的异常（成功或
    未尝试时为 ``None``）。调用方用它区分「ticket 已失效导致交换失败」与「业务接口
    真的跳到了名单外」——两者对用户的含义完全不同。
    """
    if exchange_attempted or not ctx.exchange_url or not ctx.user_token:
        return exchange_attempted, None

    from .login_forward_lifecycle import load_playback, perform_login_exchange

    started = time.monotonic()
    logger.info("login-forward reexchange tool=%s exchange_url=%s", ctx.tool_key, ctx.exchange_url)
    try:
        perform_login_exchange(ctx)
        replayed_cookies, replayed_headers = load_playback(ctx, target_host, target_path)
        _inject_login_state(ctx, headers, cookies, {"cookie": replayed_cookies, "header": replayed_headers})
        logger.info(
            "login-forward reexchange ok tool=%s elapsed=%.3fs cookies=%s headers=%s",
            ctx.tool_key,
            time.monotonic() - started,
            sorted(replayed_cookies.keys()),
            sorted(replayed_headers.keys()),
        )
    except (ToolInvokeError, ToolSSRFError) as exc:
        # 交换失败不阻塞重试路径，但要把原因带回给最终错误文案。
        logger.warning(
            "login-forward reexchange fail tool=%s elapsed=%.3fs type=%s detail=%s",
            ctx.tool_key,
            time.monotonic() - started,
            type(exc).__name__,
            strip_ctrl(str(exc)),
        )
        return True, exc
    return True, None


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
    """执行一次登录工具出站请求：回放 → 注入 → SSRF 守卫 → 受控跳转 → 重试。

    与旧实现相比的关键差异（TRD §7/§8）：
    - 出站前先读 ``login_state:{t}:{u}:{registered_domain}`` 回放已捕获的
      cookie/header；这是跨工具共享的入口，不需要每个工具重复交换。
    - **首次失败前先补交换（PRD §5 第 2/3 条）**：若声明了交换接口、userToken 非空，
      且该域无可用登录态（Redis 无键 / 键里没有匹配本次请求的凭证），先交换一次把
      凭证落盘，再回放出站——避免首次调用「不带凭证直接打业务接口」。
    - 401/403、未登录跳转、传输失败时，重新交换一次（覆盖写入）后再重试；
      无交换声明则按原逻辑处理。
    """
    if not ssrf_proxy.is_ssrf_proxy_configured():
        raise ToolInvokeError("login-state forward requires a configured SSRF proxy; aborting outbound call")

    if not target_in_allowlist(url, ctx.allowlist):
        logger.warning(
            "login-forward deny-outside-allowlist tool=%s url=%s allowlist=%s",
            ctx.tool_key,
            url,
            list(ctx.allowlist.hosts),
        )
        raise ToolInvokeError("login-state forward target is not in the business allowlist")

    # 1) 从 login_state 回放同域已捕获的 cookie/header（跨工具共享）
    from .login_forward_lifecycle import load_playback, perform_login_exchange

    target_host = str(httpx.URL(url).host or "")
    target_path = str(httpx.URL(url).path or "/")
    route = _proxy_route_summary()
    logger.info(
        "login-forward begin tool=%s url=%s route=%s read_timeout=%ss backoff=%.1fs*x",
        ctx.tool_key,
        url,
        route,
        ssrf_proxy.dify_config.SSRF_DEFAULT_READ_TIME_OUT,
        _BACKOFF_FACTOR,
    )

    playback_start = time.monotonic()
    replayed_cookies, replayed_headers = load_playback(ctx, target_host, target_path)
    logger.info(
        "login-forward playback tool=%s host=%s cookies=%s headers=%s elapsed=%.3fs",
        ctx.tool_key,
        target_host,
        sorted(replayed_cookies.keys()),
        sorted(replayed_headers.keys()),
        time.monotonic() - playback_start,
    )

    # 2) 无可用登录态时先交换，再回放。业务接口若只认交换回来的凭证（如门户的
    #    dauth），缺它时首跳必然未登录——先换一次比「打过去再兜底」可靠。
    exchange_attempted = False
    # 记录最近一次交换失败原因（preflight 或兜底重交换），让最终错误能归因到
    # 「凭证失效」而非「跳到名单外」——两者对用户的语义完全不同。
    last_exchange_failure: Exception | None = None
    if not replayed_cookies and not replayed_headers and ctx.exchange_url and ctx.user_token:
        exchange_attempted = True
        exchange_start = time.monotonic()
        logger.info(
            "login-forward preflight-exchange tool=%s exchange_url=%s",
            ctx.tool_key,
            ctx.exchange_url,
        )
        try:
            perform_login_exchange(ctx)
            replayed_cookies, replayed_headers = load_playback(ctx, target_host, target_path)
            logger.info(
                "login-forward preflight-exchange ok tool=%s elapsed=%.3fs cookies=%s headers=%s",
                ctx.tool_key,
                time.monotonic() - exchange_start,
                sorted(replayed_cookies.keys()),
                sorted(replayed_headers.keys()),
            )
        except (ToolInvokeError, ToolSSRFError) as exc:
            # 交换失败不阻塞出站：按无凭证请求发出，由后续 401/跳转路径兜底错误。
            last_exchange_failure = exc
            logger.warning(
                "login-forward preflight-exchange fail tool=%s elapsed=%.3fs type=%s detail=%s",
                ctx.tool_key,
                time.monotonic() - exchange_start,
                type(exc).__name__,
                strip_ctrl(str(exc)),
            )

    captured: dict[str, dict[str, str]] = {"cookie": replayed_cookies, "header": replayed_headers}
    _inject_login_state(ctx, headers, cookies, captured)
    # 注入键名而非值（PRD §8）。排查「首跳因没带 dauth 而 302 到登录页」时可直接从键名判定。
    logger.info(
        "login-forward inject tool=%s %s",
        ctx.tool_key,
        _injection_summary(cookies, headers),
    )

    method_lc = method.lower()
    client = ssrf_proxy._get_ssrf_client(True)

    current_url = url
    hops = 0
    max_hops = 5
    retries = 0

    while True:
        # 每跳复核允许名单（受控跳转，防跳转到名单外地址）。
        if not target_in_allowlist(current_url, ctx.allowlist):
            error = ToolInvokeError("login-state forward redirect left the business allowlist")
            # 若先前交换已失败，说明是「登录态换不出来 → 被带到站外登录页」，
            # 而非业务接口主动跳站外。把这个因果挂上去供文案归因。
            if last_exchange_failure is not None:
                raise error from last_exchange_failure
            raise error

        hop_start = time.monotonic()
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
            built_at = time.monotonic()
            response = client.send(request, follow_redirects=False)
            logger.info(
                "login-forward hop ok tool=%s url=%s hop=%s retries=%s route=%s build=%.3fs send=%.3fs status=%s",
                ctx.tool_key,
                current_url,
                hops,
                retries,
                route,
                built_at - hop_start,
                time.monotonic() - built_at,
                response.status_code,
            )
        except httpx.RequestError as exc:
            elapsed = time.monotonic() - hop_start
            detail = _describe_httpx_error(exc)
            logger.warning(
                "login-forward hop fail tool=%s url=%s hop=%s retries=%s route=%s elapsed=%.3fs "
                "kind=%s cause_type=%s cause_msg=%s detail=%s",
                ctx.tool_key,
                current_url,
                hops,
                retries,
                route,
                elapsed,
                detail["kind"],
                detail["cause_type"],
                detail["cause_msg"],
                strip_ctrl(str(exc)),
                exc_info=True,
            )
            # 传输失败时尝试一次重交换（TRD §8）
            exchange_attempted, failure = _try_reexchange(
                ctx, exchange_attempted, target_host, target_path, headers, cookies
            )
            last_exchange_failure = failure or last_exchange_failure
            if retries < LOGIN_FORWARD_MAX_RETRIES:
                retries += 1
                delay = _BACKOFF_FACTOR * (2 ** (retries - 1))
                logger.info(
                    "login-forward retry tool=%s url=%s reason=transport retries=%s delay=%.1fs",
                    ctx.tool_key,
                    current_url,
                    retries,
                    delay,
                )
                time.sleep(delay)
                continue
            error = ToolInvokeError(f"login-state forward transport failed after retries: {exc}")
            # 把交换失败挂成 cause，供错误文案区分「ticket 失效」与「目标站超时」。
            if last_exchange_failure is not None:
                raise error from last_exchange_failure
            raise error from exc

        # Squid SSRF 拒绝：不重试，直接抛出。
        if response.status_code in _RETRY_STATUS and _is_squid_block(response):
            logger.warning(
                "login-forward squid-block tool=%s url=%s status=%s server=%s via=%s",
                ctx.tool_key,
                current_url,
                response.status_code,
                response.headers.get("server", ""),
                response.headers.get("via", ""),
            )
            response.close()
            raise ToolSSRFError(f"Access to '{current_url}' was blocked by SSRF protection (login-state forward).")

        # 业务 401/403：先尝试重交换并重放，再受控重试。
        if response.status_code in _RETRY_STATUS:
            logger.warning(
                "login-forward hop auth-fail tool=%s url=%s hop=%s retries=%s status=%s %s",
                ctx.tool_key,
                current_url,
                hops,
                retries,
                response.status_code,
                _injection_summary(cookies, headers),
            )
            response.close()
            exchange_attempted, failure = _try_reexchange(
                ctx, exchange_attempted, target_host, target_path, headers, cookies
            )
            last_exchange_failure = failure or last_exchange_failure
            if retries < LOGIN_FORWARD_MAX_RETRIES:
                retries += 1
                delay = _BACKOFF_FACTOR * (2 ** (retries - 1))
                logger.info(
                    "login-forward retry tool=%s url=%s reason=auth retries=%s delay=%.1fs",
                    ctx.tool_key,
                    current_url,
                    retries,
                    delay,
                )
                time.sleep(delay)
                continue
            error = ToolInvokeError(
                f"login-state forward received {response.status_code} after retries (URL {current_url})"
            )
            if last_exchange_failure is not None:
                raise error from last_exchange_failure
            raise error

        # 跳转：受控逐跳，沉淀 Set-Cookie/Header。
        if response.status_code in (301, 302, 303, 307, 308) or response.has_redirect_location:
            location = response.headers.get("location")
            # 首跳落到名单外地址：门户这类站点用「302 → 登录页」表达"未登录"，
            # 而非 401/403。可交换时再换一轮重试原地址，而不是追跳撞名单外。
            if (
                location
                and hops == 0
                and not exchange_attempted
                and ctx.exchange_url
                and ctx.user_token
                and not target_in_allowlist(str(httpx.URL(current_url).join(location)), ctx.allowlist)
            ):
                next_url = str(httpx.URL(current_url).join(location))
                logger.warning(
                    "login-forward hop redirect-outside tool=%s url=%s location=%s hops=%s retries=%s",
                    ctx.tool_key,
                    current_url,
                    next_url,
                    hops,
                    retries,
                )
                response.close()
                exchange_attempted, failure = _try_reexchange(
                    ctx, exchange_attempted, target_host, target_path, headers, cookies
                )
                last_exchange_failure = failure or last_exchange_failure
                if retries < LOGIN_FORWARD_MAX_RETRIES:
                    retries += 1
                    delay = _BACKOFF_FACTOR * (2 ** (retries - 1))
                    logger.info(
                        "login-forward retry tool=%s url=%s reason=redirect-outside retries=%s delay=%.1fs",
                        ctx.tool_key,
                        current_url,
                        retries,
                        delay,
                    )
                    time.sleep(delay)
                    continue
                error = ToolInvokeError(
                    "login-state forward redirected to a host outside the business allowlist after retries"
                )
                if last_exchange_failure is not None:
                    raise error from last_exchange_failure
                raise error
            if location and hops < max_hops:
                # 跳转链路捕获以交换声明为准：capture 描述的是「交换/跳转响应里留下什么」，
                # 根级 x-login-forward 的 capture 只在纯直传声明里才有意义。
                capture_rules = (
                    ctx.exchange_declaration.captures
                    if ctx.exchange_declaration is not None
                    else (ctx.forward_declaration.captures if ctx.forward_declaration is not None else [])
                )
                _apply_captures(response, capture_rules, captured)
                _inject_login_state(ctx, headers, cookies, captured)
                next_url = str(httpx.URL(current_url).join(location))
                logger.info(
                    "login-forward hop redirect tool=%s hop=%s from=%s to=%s status=%s %s",
                    ctx.tool_key,
                    hops,
                    current_url,
                    next_url,
                    response.status_code,
                    _injection_summary(cookies, headers),
                )
                current_url = next_url
                response.close()
                hops += 1
                continue
            response.close()
            logger.warning(
                "login-forward redirect overflow tool=%s url=%s hops=%s max_hops=%s",
                ctx.tool_key,
                current_url,
                hops,
                max_hops,
            )
            raise ToolInvokeError("login-state forward redirect exceeded the maximum hop limit")

        return response
