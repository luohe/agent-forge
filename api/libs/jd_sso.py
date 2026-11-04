"""JD Unified SSO (ssa.jd.com) protocol gateway.

Thin wrapper for the ssa ``GET /api/verifyTicket`` call. Holds no business logic,
no DB, no controller concerns, no log records — logging policy lives upstream in
controllers/services where exceptions surface with safe context.

Protocol reference: docs/action/需求开发/03-TRD/console-jd-sso-login-backend.md §3.2.
"""

import hashlib
import logging
import socket
import time
import urllib.parse
from dataclasses import dataclass

import httpx
from pydantic import BaseModel

from core.helper.http_client_pooling import get_pooled_http_client

module_logger = logging.getLogger(__name__)

# Independent pool from ``libs/oauth._http_client``: the ssa call site has
# stricter tail-latency requirements (3s connect / 10s read) than GitHub/Google
# endpoints, so the timeout policy is owned here, not shared.
_http_client: httpx.Client = get_pooled_http_client(
    "jd_sso:default",
    lambda: httpx.Client(
        timeout=httpx.Timeout(connect=3.0, read=10.0, write=10.0, pool=5.0),
        limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
    ),
)


@dataclass
class JdSsoUserInfo:
    """Identity translated from ssa REQ_DATA to dify's OAuth-compatible shape.

    ``username`` is the ERP pin (provider=id/openid); ``email`` is the
    {username}@jd.com address (or ssa's returned email); ``fullname`` is the
    Chinese display name.
    """

    username: str
    email: str
    fullname: str


class SsoTicketInvalidError(Exception):
    """ssa returned REQ_FLAG=false for the ticket (forged, expired, or consumer mismatch)."""


class SsoServiceError(Exception):
    """ssa unreachable / HTTP error / malformed response. Callers should treat as transient."""


class _ReqData(BaseModel):
    """ssa REQ_DATA on success.

    All fields optional — on failure ssa returns ``REQ_DATA: {}`` and the empty
    dict must still validate so the surrounding ``REQ_FLAG=False`` check runs
    first; otherwise the pydantic ValidationError swallows the "ticket invalid"
    reasoning into "malformed body" (observed against ssa.jdtest.net 2026-11-04).
    """

    username: str = ""
    email: str = ""
    fullname: str = ""


class _VerifyTicketSuccessBody(BaseModel):
    REQ_FLAG: bool
    # 失败时 ssa 给机器可读的拒因(REQ_CODE),诊断必需。REQ_MSG 不取 ——
    # 上游消息可能内嵌 ticket 原文,违反 B5.6 凭证不入日志的 hardening。
    REQ_CODE: int | None = None
    REQ_DATA: _ReqData | None = None


class _GetTicketBody(BaseModel):
    """ssa getTicket response — REQ_DATA is the formal ticket string on success.

    On failure ssa returns ``REQ_DATA: {}`` (same empty-dict trap as
    verifyTicket), so the field must accept both shapes and let the
    ``REQ_FLAG`` check run first.
    """

    REQ_FLAG: bool
    REQ_CODE: int | None = None
    REQ_DATA: str | dict | None = None


def _get_local_ip() -> str:
    """Best-effort outbound IPv4 for the ``ip=`` sign-field.

    Uses the UDP connect trick (no packet sent); falls back to loopback when the
    host has no non-loopback interface. Never raises.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def _sign(app_token: str, timestamp_ms: int, ticket: str) -> str:
    """Lowercase hex MD5 of ``appToken + timestamp_ms + ticket``.

    Byte-equal to Node ``crypto.createHash('md5').update(token + time + ticket).digest('hex')``.
    """
    payload = f"{app_token}{timestamp_ms}{ticket}".encode()
    return hashlib.md5(payload).hexdigest()


def verify_ticket(
    ticket: str,
    request_url: str,
    *,
    app_key: str,
    app_token: str,
    app_url: str,
    local_ip: str | None = None,
    http_client: httpx.Client | None = None,
) -> JdSsoUserInfo:
    """Call ``{app_url}/api/verifyTicket`` and translate the response.

    Args:
        ticket: sso cookie value planted by ssa.jd.com on the .jd.com parent domain.
        request_url: the original incoming URL (used by ssa for log correlation only).
        app_key: JD_SSO_KEY.
        app_token: JD_SSO_TOKEN — never logged.
        app_url: JD_SSO_APP_URL (may end with or without trailing slash).
        local_ip: explicit outbound IPv4 override (tests); defaults to ``_get_local_ip()``.
        http_client: explicit httpx client override (tests); defaults to the pooled one.

    Raises:
        SsoTicketInvalidError: ssa explicitly rejected the ticket.
        SsoServiceError: ssa unreachable / HTTP >= 4xx / malformed body.
    """
    normalized_base = app_url.rstrip("/")
    if not normalized_base:
        raise SsoServiceError("JD_SSO_APP_URL is empty")

    timestamp_ms = int(time.time() * 1000)
    sign = _sign(app_token, timestamp_ms, ticket)
    ip = local_ip if local_ip is not None else _get_local_ip()

    query = urllib.parse.urlencode(
        {
            "ticket": ticket,
            "url": request_url,
            "ip": ip,
            "app": app_key,
            "time": timestamp_ms,
            "sign": sign,
        }
    )
    endpoint = f"{normalized_base}/api/verifyTicket?{query}"

    client = http_client if http_client is not None else _http_client
    try:
        response = client.get(endpoint)
    except httpx.TimeoutException as e:
        raise SsoServiceError(f"ssa verifyTicket timeout: {type(e).__name__}") from e
    except httpx.RequestError as e:
        raise SsoServiceError(f"ssa verifyTicket network error: {type(e).__name__}") from e

    if response.status_code >= 400:
        raise SsoServiceError(f"ssa verifyTicket returned HTTP {response.status_code}")

    try:
        body = _VerifyTicketSuccessBody.model_validate(response.json())
    except Exception as e:
        raise SsoServiceError("ssa verifyTicket returned malformed body") from e

    if not body.REQ_FLAG:
        # Never include the ticket or the ssa error msg in the exception:
        # the ticket is a credential, and the upstream msg often embeds it.
        # Machine-readable REQ_CODE is safe — it's a constant category tag.
        raise SsoTicketInvalidError(f"ssa rejected ticket (code={body.REQ_CODE})")

    if body.REQ_DATA is None or not (body.REQ_DATA.username and body.REQ_DATA.email):
        raise SsoServiceError("ssa verifyTicket returned incomplete REQ_DATA")

    return JdSsoUserInfo(
        username=body.REQ_DATA.username,
        email=body.REQ_DATA.email,
        fullname=body.REQ_DATA.fullname,
    )


def exchange_service_ticket(
    service_ticket: str,
    request_url: str,
    *,
    app_key: str,
    app_token: str,
    app_url: str,
    local_ip: str | None = None,
    http_client: httpx.Client | None = None,
) -> str:
    """Exchange a one-shot ``sso_service_ticket`` for the formal ``sso.jd.com`` ticket.

    Cross-domain path (ssa §5.3 ``GET /api/getTicket``): when the console host
    sits outside the ssa cookie scope, ssa appends a **30-second, single-use**
    ``sso_service_ticket`` to the ReturnUrl instead of planting the cookie.
    That service ticket is NOT verifiable — feeding it to ``verify_ticket``
    fails with REQ_CODE=3 (TICKET_ERROR). It must first be swapped here for the
    formal ticket, which ``verify_ticket`` then accepts (and which mirrors what
    the ``sso.jd.com`` cookie carries in the same-domain path).

    Raises:
        SsoTicketInvalidError: ssa explicitly rejected the service ticket
            (expired > 30s, already consumed, or forged).
        SsoServiceError: ssa unreachable / HTTP >= 4xx / malformed body.
    """
    normalized_base = app_url.rstrip("/")
    if not normalized_base:
        raise SsoServiceError("JD_SSO_APP_URL is empty")

    timestamp_ms = int(time.time() * 1000)
    sign = _sign(app_token, timestamp_ms, service_ticket)
    ip = local_ip if local_ip is not None else _get_local_ip()

    query = urllib.parse.urlencode(
        {
            "sso_service_ticket": service_ticket,
            "url": request_url,
            "ip": ip,
            # Device fingerprint (天盾 td.js) is a browser-side artifact; the
            # server-side callback has none and ssa accepts an empty value.
            "fp": "",
            "app": app_key,
            "time": timestamp_ms,
            "sign": sign,
        }
    )
    endpoint = f"{normalized_base}/api/getTicket?{query}"

    client = http_client if http_client is not None else _http_client
    try:
        response = client.get(endpoint)
    except httpx.TimeoutException as e:
        raise SsoServiceError(f"ssa getTicket timeout: {type(e).__name__}") from e
    except httpx.RequestError as e:
        raise SsoServiceError(f"ssa getTicket network error: {type(e).__name__}") from e

    if response.status_code >= 400:
        raise SsoServiceError(f"ssa getTicket returned HTTP {response.status_code}")

    try:
        body = _GetTicketBody.model_validate(response.json())
    except Exception as e:
        raise SsoServiceError("ssa getTicket returned malformed body") from e

    if not body.REQ_FLAG:
        # Same B5.6 hardening as verify_ticket: no ticket / REQ_MSG echo,
        # only the machine-readable category code.
        raise SsoTicketInvalidError(f"ssa rejected service ticket (code={body.REQ_CODE})")

    if not isinstance(body.REQ_DATA, str) or not body.REQ_DATA:
        raise SsoServiceError("ssa getTicket returned incomplete REQ_DATA")

    return body.REQ_DATA
