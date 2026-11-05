"""登录态交换与生命周期 — TRD §6/§7/§8 Source of Truth。

闭环三件事：

1. **交换执行** ``perform_login_exchange``：调用 ``x-login-exchange`` 声明的接口
   （独立 SSRF 守护，不进业务名单），按 ``capture`` 声明解析响应，按 cookie 自己
   的 ``Domain`` / header 的 ``source_host`` 用 PSL 分桶，AES-256-GCM 加密写入
   per-domain 键，同步索引。
2. **读取回放** ``load_playback``：出站时按 target_host 找到命中的 domain，解密
   后按 RFC 6265 匹配规则挑出可用 cookie/header。
3. **TTL 管理**：每项捕获值单独 ``expires_at``，按 §5 优先级计算；键 TTL = 最早项。

并发去重、登出主动清理、容量硬上限本期不做（需求池"已知缺口"），按方案 A 实现：
digest 不匹配整键清、TTL 自然过期、无锁各自交换。

sink 拆分(决策 5.5 / 后端 TRD §4.3):
``persist_exchange_captures`` 拆为 ``compute_captures``(纯函数,不写 Redis) + 薄包装写 Redis;
``perform_login_exchange`` 接受可选 ``sink`` 参数,缺省 = 模块级 ``persist_exchange_captures``,
保持既有 web 场景行为完全等价;触发器场景传入 ``sink=write_captures_to_trigger_binding``,
把捕获项写 PG ``offline_login_bindings`` 而不是 Redis ``login_state``。
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from core.helper import ssrf_proxy
from core.tools.errors import ToolInvokeError, ToolSSRFError

from .login_forward import LoginForwardContext, strip_ctrl
from .login_forward_crypto import LoginForwardCrypto, LoginForwardCryptoError
from .login_forward_domain import (
    cookie_domain_match,
    cookie_path_match,
    parse_set_cookie,
    playback_sort,
    registered_domain,
)
from .login_forward_store import (
    compute_login_state_ttl_seconds,
    delete_login_state,
    read_login_state,
    read_login_state_domains,
    write_login_state,
)

logger = logging.getLogger(__name__)

_SSRF_BLOCKED_SIGNAL = ("squid",)
_EXCHANGE_DEFAULT_TTL_SECONDS = 3600  # PRD §6 第 4 顺位默认（工具未配时）


def _is_squid_block(response: httpx.Response) -> bool:
    server = response.headers.get("server", "").lower()
    via = response.headers.get("via", "").lower()
    return any(sig in server or sig in via for sig in _SSRF_BLOCKED_SIGNAL)


def _audit(event: str, **fields: Any) -> None:
    """TRD §11 结构化审计日志（白名单字段）。"""
    allowed = {
        "tenant_id",
        "user_id",
        "session_id",
        "registered_domain",
        "source_host",
        "target_host",
        "tool_key",
        "event",
        "status",
        "cookies_count",
        "headers_count",
        "cookies_used",
        "headers_used",
        "expired_count",
        "expires_at_min",
        "expires_at_max",
        "exchange_status",
        "error_type",
        # B2 run 归属（由 middleware 核对后回填，仅审计用）
        "runner_instance_id",
        "runner_generation",
    }
    safe = {k: v for k, v in fields.items() if k in allowed}
    kv = " ".join(f"{k}={v}" for k, v in safe.items())
    logger.info("login_state event=%s %s", event, kv)


# ─────── TTL 计算（TRD §5）───────


def _resolve_item_expires_at(
    *,
    set_cookie_max_age: int | None = None,
    set_cookie_expires: int | None = None,
    expires_path_seconds: int | None = None,
    jwt_exp: int | None = None,
    default_ttl_seconds: int | None = 0,
    now: int | None = None,
) -> int:
    """按 PRD §6 优先级计算单项 expires_at（epoch 秒）。取到即停。

    ``default_ttl_seconds`` 三态：
    - ``None``：**不兜底**，保留 ``0``（"无自然寿命"原始事实）。单行两步 preview
      专用 —— preview 时刻用户尚未选定 policy，由 service confirm 按 policy 兜底；
    - ``0``（历史缺省）：兜 ``_EXCHANGE_DEFAULT_TTL_SECONDS``（运行时 replay 与
      未接线路径的既有行为）；
    - ``>0``：兜 ``now + default_ttl_seconds``（调用方已按 policy 接线）。
    """
    now = now if now is not None else int(time.time())
    if set_cookie_expires:
        return set_cookie_expires
    if set_cookie_max_age and set_cookie_max_age > 0:
        return now + set_cookie_max_age
    if expires_path_seconds and expires_path_seconds > 0:
        return now + expires_path_seconds
    if jwt_exp and jwt_exp > 0:
        return jwt_exp
    if default_ttl_seconds is None:
        return 0
    ttl = default_ttl_seconds or _EXCHANGE_DEFAULT_TTL_SECONDS
    return now + ttl


def _try_jwt_exp(value: str) -> int | None:
    """尝试把 value 当 JWT 解析，取 ``exp`` 声明；非 JWT 或无 exp 返回 None。"""
    parts = value.split(".")
    if len(parts) != 3:
        return None
    try:
        import base64

        payload = parts[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload.encode()))
        exp = data.get("exp")
        return int(exp) if isinstance(exp, (int, float)) and exp > 0 else None
    except Exception:
        return None


# ─────── 捕获解析（TRD §6 步骤 2）───────


def _parse_captures(
    response: httpx.Response,
    source_host: str,
    captures: list[Any],
    default_ttl_seconds: int | None = 0,
) -> list[dict[str, Any]]:
    """从交换响应解析捕获项，每项带 expires_at 与归属信息。

    - ``set-cookie``：解析 Domain/Path/Max-Age/Expires/HttpOnly/Secure。
    - ``header``：取声明名对应响应头值；``source_host`` = 响应主机。
    - ``body``：按 ``path`` 取 JSON 值；必须存在 ``replay``才落盘；``template``
      已在此处渲染成最终值。
    """
    now = int(time.time())
    items: list[dict[str, Any]] = []
    captures = captures or [{"kind": "set-cookie", "name": "*"}]  # 缺省捕获全部 cookie

    for rule in captures:
        kind = getattr(rule, "kind", None) or (rule.get("kind") if isinstance(rule, dict) else None)
        name_pat = getattr(rule, "name", None) or (rule.get("name") if isinstance(rule, dict) else None) or "*"
        path_expr = getattr(rule, "path", None) or (rule.get("path") if isinstance(rule, dict) else None)
        replay = getattr(rule, "replay", None) or (rule.get("replay") if isinstance(rule, dict) else None)

        if kind == "set-cookie":
            for raw in response.headers.get_list("set-cookie"):
                parsed = parse_set_cookie(raw, source_host)
                if parsed is None:
                    continue
                if name_pat != "*" and parsed["name"].lower() != str(name_pat).lower():
                    continue
                # TTL 优先级 1：Set-Cookie Max-Age / Expires（parse_set_cookie 已算好）
                if parsed["expires_at"] == 0:
                    parsed["expires_at"] = _resolve_item_expires_at(default_ttl_seconds=default_ttl_seconds, now=now)
                parsed["kind"] = "cookie"
                parsed["created_at"] = now
                items.append(parsed)

        elif kind == "header":
            if name_pat == "*":
                continue  # header 不允许通配
            value = response.headers.get(str(name_pat))
            if not value:
                continue
            items.append(
                {
                    "kind": "header",
                    "name": strip_ctrl(str(name_pat)),
                    "value": strip_ctrl(value),
                    "source_host": source_host,
                    "expires_at": _resolve_item_expires_at(
                        jwt_exp=_try_jwt_exp(value),
                        default_ttl_seconds=default_ttl_seconds,
                        now=now,
                    ),
                    "created_at": now,
                }
            )

        elif kind == "body":
            if not path_expr or not replay:
                continue  # PRD §4.2：body 必须写 replay
            try:
                payload = response.json()
            except (ValueError, TypeError):
                continue
            value: Any = payload
            for seg in str(path_expr).lstrip("$.").split("."):
                if not isinstance(value, dict):
                    value = None
                    break
                value = value.get(seg)
            if value is None:
                continue
            # expiresPath（优先级 2）
            exp_path_sec: int | None = None
            exp_path = getattr(rule, "expires_path", None) or (
                rule.get("expiresPath") if isinstance(rule, dict) else None
            )
            if exp_path:
                exp_val: Any = payload
                for seg in str(exp_path).lstrip("$.").split("."):
                    if not isinstance(exp_val, dict):
                        exp_val = None
                        break
                    exp_val = exp_val.get(seg)
                if isinstance(exp_val, (int, float)) and exp_val > 0:
                    exp_path_sec = int(exp_val)

            expires_at = _resolve_item_expires_at(
                expires_path_seconds=exp_path_sec,
                jwt_exp=_try_jwt_exp(str(value)),
                default_ttl_seconds=default_ttl_seconds,
                now=now,
            )
            # 按 replay 渲染最终形态
            rep_in = replay.get("in") if isinstance(replay, dict) else None
            rep_name = replay.get("name") if isinstance(replay, dict) else None
            rep_tmpl = replay.get("template") if isinstance(replay, dict) else None
            if not rep_in or not rep_name:
                continue
            final_value = str(rep_tmpl).replace("{value}", str(value)) if rep_tmpl else str(value)
            if rep_in == "cookie":
                items.append(
                    {
                        "kind": "cookie",
                        "name": strip_ctrl(str(rep_name)),
                        "value": strip_ctrl(final_value),
                        "domain": source_host,
                        "path": "/",
                        "host_only": True,
                        "secure": False,
                        "http_only": False,
                        "source_host": source_host,
                        "expires_at": expires_at,
                        "created_at": now,
                    }
                )
            elif rep_in == "header":
                items.append(
                    {
                        "kind": "header",
                        "name": strip_ctrl(str(rep_name)),
                        "value": strip_ctrl(final_value),
                        "source_host": source_host,
                        "expires_at": expires_at,
                        "created_at": now,
                    }
                )
    return items


# ─────── 写入（TRD §6 步骤 3-4）───────


def _merge_items(existing: list[dict], new: list[dict], key_fields: tuple) -> list[dict]:
    """按 key_fields 多元组冲突解决：新覆盖旧；无冲突追加（TRD §8.1）。"""
    index = {tuple(str(c.get(k, "")) for k in key_fields): c for c in existing}
    for c in new:
        index[tuple(str(c.get(k, "")) for k in key_fields)] = c
    return list(index.values())


# sink 形态(决策 5.5): ``Callable[[LoginForwardContext, list[dict]], None]``
# - web 场景缺省 = ``persist_exchange_captures``(本模块),写 Redis ``login_state``
# - 触发器场景由 ``offline_login_binding.service`` 传入写 PG binding 的 sink
LoginCaptureSink = Callable[["LoginForwardContext", "list[dict[str, Any]]"], None]


@dataclass
class CaptureBucket:
    """单 domain 的待写盘结果(纯函数 ``compute_captures`` 产出)。"""

    registered_domain: str
    state: dict[str, Any]
    ttl: int
    cookies_count: int
    headers_count: int


@dataclass
class ComputeCapturesResult:
    """``compute_captures`` 返回值:bucket 集合 + 待 evict 的 domain 列表。

    - ``buckets``: ``{registered_domain: CaptureBucket}``,key 为最终命中的 PSL。
    - ``deleted``: digest 不匹配或全过期的 domain,默认 sink 据此主动 ``delete_login_state``;
      触发器 sink 可忽略(PG binding 是覆盖语义,没有 evict 老键的需求)。
    """

    buckets: dict[str, CaptureBucket]
    deleted: list[str]


def compute_captures(
    ctx: LoginForwardContext,
    items: list[dict[str, Any]],
) -> ComputeCapturesResult:
    """纯函数(不写 Redis):把捕获项按 PSL 分桶 + digest-evict 校验 + merge + 过期清理。

    设计意图(后端 TRD §4.3 / 决策 5.5):
    - sink 拆分让 ``seal to PG`` 与 ``write to Redis login_state`` 解耦。
    - 纯函数意味着触发器 sink 不再依赖"先解出 ex-state 再决定怎么写"的副作用。
    - digest-evict 校验在这里完成并保持原行为(``_audit("evict.token_mismatch", ...)``),
      但删除 Redis 键由调用方决定(默认 sink 删,触发器 sink 不删,因为不写 Redis)。
    """
    result = ComputeCapturesResult(buckets={}, deleted=[])
    if not items:
        return result
    crypto = LoginForwardCrypto()
    now = int(time.time())

    # 按 item 归属域分桶
    buckets: dict[str, dict[str, list[dict]]] = {}
    for item in items:
        if item.get("kind") == "cookie":
            rd = registered_domain(str(item.get("domain") or item.get("source_host") or ""))
            bucket = buckets.setdefault(rd, {"cookies": [], "headers": []})
            bucket["cookies"].append(item)
        elif item.get("kind") == "header":
            rd = registered_domain(str(item.get("source_host") or ""))
            bucket = buckets.setdefault(rd, {"cookies": [], "headers": []})
            bucket["headers"].append(item)

    for rd, bucket in buckets.items():
        if not rd:
            continue
        # digest 校验：若已有键且 digest 不一致 → 整键重写
        exist_blob = read_login_state(ctx.tenant_id, ctx.user_id, rd)
        existing_cookies: list[dict] = []
        existing_headers: list[dict] = []
        if exist_blob is not None:
            try:
                plain = crypto.decrypt(exist_blob, ctx.tenant_id, ctx.user_id, rd, ctx.user_token)
                state = json.loads(plain.decode("utf-8"))
                existing_cookies = list(state.get("cookies") or [])
                existing_headers = list(state.get("headers") or [])
            except (LoginForwardCryptoError, ValueError, TypeError):
                result.deleted.append(rd)
                _audit(
                    "evict.token_mismatch",
                    tenant_id=ctx.tenant_id,
                    user_id=ctx.user_id,
                    registered_domain=rd,
                    cookies_dropped=0,
                    headers_dropped=0,
                )

        merged_cookies = _merge_items(existing_cookies, bucket["cookies"], ("name", "domain", "path"))
        merged_headers = _merge_items(existing_headers, bucket["headers"], ("name", "source_host"))
        # 清理已过期
        merged_cookies = [c for c in merged_cookies if int(c.get("expires_at") or 0) > now]
        merged_headers = [h for h in merged_headers if int(h.get("expires_at") or 0) > now]
        if not merged_cookies and not merged_headers:
            if rd not in result.deleted:
                result.deleted.append(rd)
            continue

        digest_hex = crypto.user_token_digest(ctx.user_token, ctx.tenant_id, ctx.user_id, rd).hex()
        state = {
            "user_token_digest": digest_hex,
            "cookies": merged_cookies,
            "headers": merged_headers,
            "updated_at": now,
        }
        ttl = compute_login_state_ttl_seconds(merged_cookies + merged_headers, now=now)
        if ttl <= 0:
            continue
        result.buckets[rd] = CaptureBucket(
            registered_domain=rd,
            state=state,
            ttl=ttl,
            cookies_count=len(merged_cookies),
            headers_count=len(merged_headers),
        )
    return result


def persist_exchange_captures(
    ctx: LoginForwardContext,
    items: list[dict[str, Any]],
) -> None:
    """默认 sink(决策 5.5):``compute_captures`` 之后写 Redis login_state。

    行为完全等价于拆分前的同名函数:把捕获项按 cookie.Domain / header.source_host
    的 PSL 分桶,加密后写入 per-domain 键,同步索引,被 evict 的 domain 主动删除。
    """
    if not items:
        return
    result = compute_captures(ctx, items)
    crypto = LoginForwardCrypto()

    for rd in result.deleted:
        delete_login_state(ctx.tenant_id, ctx.user_id, rd)

    for rd, bucket in result.buckets.items():
        blob = crypto.encrypt(json.dumps(bucket.state).encode("utf-8"), ctx.tenant_id, ctx.user_id, rd, ctx.user_token)
        write_login_state(ctx.tenant_id, ctx.user_id, rd, blob, ttl_seconds=bucket.ttl)
        _audit(
            "exchange.ok",
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            registered_domain=rd,
            cookies_count=bucket.cookies_count,
            headers_count=bucket.headers_count,
        )


# ─────── 读取回放（TRD §7）───────


def load_playback(
    ctx: LoginForwardContext,
    target_host: str,
    target_path: str = "/",
) -> tuple[dict[str, str], dict[str, str]]:
    """出站时按 target_host 找到命中的 domain，解密后按 RFC 6265 匹配规则挑出可用。

    返回 ``(cookies, headers)`` 两个字典（name → value），已过期项剔除。
    digest 不匹配时整键删除（方案 A 被动清理）。

    纯同域直传（``x-login-forward``、无 ``x-login-exchange``）从未发生过交换，
    ``login_state`` 必然为空；此时不构造 crypto，直接返回空，避免对 SECRET_KEY
    的无效依赖（尤其在独立 agent-node 进程内不经过 Flask 的 ``ext_set_secretkey``）。
    """
    target_rd = registered_domain(target_host)
    if not target_rd:
        return {}, {}

    idx = read_login_state_domains(ctx.tenant_id, ctx.user_id)
    if target_rd not in idx:
        _audit(
            "playback.miss",
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            registered_domain=target_rd,
            target_host=target_host,
        )
        return {}, {}

    blob = read_login_state(ctx.tenant_id, ctx.user_id, target_rd)
    if blob is None:
        return {}, {}

    # 有键才构造 crypto；construction 可能因 SECRET_KEY 缺失抛错，调用方按 playback.miss 兜底。
    try:
        crypto = LoginForwardCrypto()
    except LoginForwardCryptoError:
        _audit(
            "playback.miss",
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            registered_domain=target_rd,
            target_host=target_host,
            error_type="crypto_unavailable",
        )
        return {}, {}
    try:
        plain = crypto.decrypt(blob, ctx.tenant_id, ctx.user_id, target_rd, ctx.user_token)
        state = json.loads(plain.decode("utf-8"))
    except (LoginForwardCryptoError, ValueError, TypeError):
        delete_login_state(ctx.tenant_id, ctx.user_id, target_rd)
        _audit(
            "evict.token_mismatch",
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            registered_domain=target_rd,
        )
        return {}, {}

    now = int(time.time())
    cookies: dict[str, str] = {}
    headers: dict[str, str] = {}
    expired_count = 0

    match_cookies = []
    for c in state.get("cookies") or []:
        if not cookie_domain_match(str(c.get("domain") or ""), target_host):
            continue
        if not cookie_path_match(str(c.get("path") or "/"), target_path):
            continue
        if int(c.get("expires_at") or 0) <= now:
            expired_count += 1
            continue
        if c.get("secure") and not target_host:  # secure cookie 仅 https（调用方已保证）
            pass
        match_cookies.append(c)

    for c in playback_sort(match_cookies):
        n = str(c.get("name") or "")
        v = str(c.get("value") or "")
        if n and v:
            cookies[n] = v

    for h in state.get("headers") or []:
        if str(h.get("source_host") or "") != target_host:
            continue
        if int(h.get("expires_at") or 0) <= now:
            expired_count += 1
            continue
        n = str(h.get("name") or "")
        v = str(h.get("value") or "")
        if n and v:
            headers[n] = v

    if expired_count:
        _audit(
            "evict.expired",
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            registered_domain=target_rd,
            expired_count=expired_count,
        )
    if cookies or headers:
        _audit(
            "playback.ok",
            tenant_id=ctx.tenant_id,
            user_id=ctx.user_id,
            registered_domain=target_rd,
            target_host=target_host,
            cookies_used=len(cookies),
            headers_used=len(headers),
        )
    return cookies, headers


# ─────── 交换执行（TRD §6 步骤 1）───────


def perform_login_exchange(
    ctx: LoginForwardContext,
    *,
    sink: LoginCaptureSink | None = None,
) -> bool:
    """调用 ``x-login-exchange`` 接口，捕获并持久化。成功返回 True，失败抛 ToolInvokeError。

    - 交换地址独立 SSRF 检查（不进业务名单），但必须 https。
    - ``is_ssrf_proxy_configured()`` 为假时拒绝（B4）。
    - 仅 GET/POST 支持（交换接口本义）。
    - userToken 注入按 ``user_token_in`` 规则带回放到交换请求。
    - 交换请求自身 CR/LF sanitize。

    ``sink`` 参数(决策 5.5 后端 TRD §4.3):
    - 缺省 ``None`` → 调本模块 ``persist_exchange_captures`` 写 Redis ``login_state``(既有行为)。
    - 触发器场景传入自定义 sink(如 ``write_captures_to_trigger_binding``)替代默认写盘;
      sink 在 captures 解析之后调用,签名 ``(ctx, items) -> None``。
    - 自定义 sink 时不要求 sink 内部走 ``_parse_captures`` / ``_resolve_item_expires_at``,
      这两个已在 ``persist_exchange_captures`` 之前的 ``_parse_captures`` 步骤完成。
    """
    if not ssrf_proxy.is_ssrf_proxy_configured():
        raise ToolInvokeError("login-state forward requires a configured SSRF proxy; aborting exchange call")
    exchange_url = ctx.exchange_url
    if not exchange_url or not exchange_url.startswith("https://"):
        raise ToolInvokeError(f"exchange address must be a non-empty https url: {exchange_url!r}")

    # 单条 exchange 请求：注入 userToken + forward.cookies（来自 run_binding 同域 cookie）
    headers: dict[str, str] = {}
    cookies: dict[str, str] = {}
    dl = ctx.declaration
    # 调用方均在确认存在 exchange_url 后进入，此处必然是交换声明；防御空指。
    if dl is None or dl.source != "x-login-exchange":
        raise ToolInvokeError("perform_login_exchange requires an exchange declaration context")
    if dl.user_token_in == "cookie":
        cookies[dl.user_token_name] = ctx.user_token
    else:
        headers[dl.user_token_name] = ctx.user_token

    # forward.cookies / all：把所有同域 cookie 带出去换
    # 注：交换请求的 cookie 来源是 run_binding.cookies（入口已过滤）
    # 具体由 _tool_call / _attach 链路从 run_binding 注入，这里只做用户 userToken 注入

    # sanitize
    headers = {k: v for k, v in ((strip_ctrl(str(k)), strip_ctrl(str(v))) for k, v in headers.items()) if k and v}
    cookies = {k: v for k, v in ((strip_ctrl(str(k)), strip_ctrl(str(v))) for k, v in cookies.items()) if k and v}

    client = ssrf_proxy._get_ssrf_client(True)
    method = (ctx.exchange_method or "post").lower()
    started = time.monotonic()
    logger.info(
        "login-exchange begin tool=%s url=%s method=%s has_body=%s cookies=%s headers=%s",
        ctx.tool_key,
        exchange_url,
        method,
        bool(dl.body),
        sorted(cookies.keys()),
        sorted(headers.keys()),
    )
    try:
        # 交换请求的 30s 超时放在 request extensions（build_request 不接受 timeout 参数，
        # httpx 的 send 同样不接受）。request.extensions["timeout"] 会被 transport 层读取。
        request = client.build_request(
            method=method,
            url=exchange_url,
            headers=headers,
            cookies=cookies,
            json=dl.body or None,
            extensions={"timeout": {"connect": 30.0, "read": 30.0, "write": 30.0, "pool": 30.0}},
        )
        response = client.send(request, follow_redirects=False)
    except httpx.RequestError as exc:
        cause = exc.__cause__
        logger.warning(
            "login-exchange fail tool=%s url=%s elapsed=%.3fs kind=%s cause_type=%s cause_msg=%s detail=%s",
            ctx.tool_key,
            exchange_url,
            time.monotonic() - started,
            type(exc).__name__,
            type(cause).__name__ if cause is not None else "",
            strip_ctrl(str(cause))[:200] if cause is not None else "",
            strip_ctrl(str(exc)),
            exc_info=True,
        )
        raise ToolInvokeError(f"login-state exchange transport failed: {type(exc).__name__}") from exc

    logger.info(
        "login-exchange response tool=%s url=%s elapsed=%.3fs status=%s server=%s via=%s",
        ctx.tool_key,
        exchange_url,
        time.monotonic() - started,
        response.status_code,
        response.headers.get("server", ""),
        response.headers.get("via", ""),
    )

    if _is_squid_block(response):
        response.close()
        raise ToolSSRFError(f"Access to '{exchange_url}' was blocked by SSRF protection (login-state exchange).")

    try:
        if response.status_code >= 400:
            _audit(
                "exchange.fail",
                tenant_id=ctx.tenant_id,
                user_id=ctx.user_id,
                exchange_status=response.status_code,
            )
            raise ToolInvokeError(f"login-state exchange failed with status {response.status_code}")
        # 交换最终响应主机
        exchange_final_host = str(response.url.host or "")
        items = _parse_captures(
            response,
            source_host=exchange_final_host,
            captures=list(dl.captures),
            default_ttl_seconds=ctx.default_ttl_seconds,
        )
        if not items:
            raise ToolInvokeError("login-state exchange did not yield any capture values")
        # 关键: 缺省 sink 通过模块属性查找 ``persist_exchange_captures``,
        # 让 monkeypatch.setattr(lifecycle, "persist_exchange_captures", ...) 仍然生效
        # (test_login_forward_exchange._ssrf_configured_and_persisted 依赖该行为)。
        effective_sink = sink if sink is not None else persist_exchange_captures
        effective_sink(ctx, items)
        return True
    finally:
        response.close()


__all__ = [
    "CaptureBucket",
    "ComputeCapturesResult",
    "LoginCaptureSink",
    "compute_captures",
    "compute_login_state_ttl_seconds",
    "load_playback",
    "perform_login_exchange",
    "persist_exchange_captures",
]
