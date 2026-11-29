"""Console → Node Agent HTTP transport (Task 14) — the gevent-side wiring.

``NodeAgentClient`` (Task 10) is transport-agnostic: it forwards Node Agent
traffic through an injected ``_Transport``. This module is that transport for the
Console API, which runs on gevent (G-5), so it uses a synchronous pooled
``httpx.Client`` and yields SSE bytes verbatim — no asyncio loop, no body parsing.

Nodes live on the internal network at private addresses, so requests go direct
(``trust_env=False``) and must NOT route through the SSRF/Squid proxy, which
rejects private targets. Every call is bounded by a timeout (Release It!); the
streaming read timeout is deliberately long because a Runner SSE turn can idle
between deltas while the model thinks.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Any

import httpx

from core.agent_sdk.exceptions import NodeConfigFault, NodeStaleOperation, RunnerContainerGone
from core.helper.http_client_pooling import get_pooled_http_client

logger = logging.getLogger(__name__)

# Lifecycle endpoint suffixes whose node error codes classify lifecycle faults.
_LIFECYCLE_PATH_SUFFIXES = ("/ensure", "/destroy", "/recreate")
# Permanent 400s: retrying cannot succeed until the deployment is fixed.
_CONFIG_FAULT_CODES = frozenset(
    {"invalid_lifecycle_body", "forbidden_runtime_env", "invalid_runtime_role", "invalid_data_path"}
)
# 409s that mean "superseded or unknown": the operation is a no-op, not a failure.
# ``runner_container_gone`` is translated separately (physical fact) and
# ``runner_starting`` is transient cold-start protection — neither maps here.
# Note: 401/403 (control-token mismatch) are deployment config errors but stay
# transient (bounded by the task's max_retries) — no dedicated class, by design.
_STALE_OPERATION_CODES = frozenset({"runtime_identity_conflict", "stale_runtime_instance"})

# A message turn can idle between SSE deltas while the model thinks, so the read
# timeout is derived from the application Run deadline plus a shutdown buffer.
_STREAM_READ_TIMEOUT_BUFFER_SECONDS = 60.0
_CONNECT_TIMEOUT_SECONDS = 10.0
_WRITE_TIMEOUT_SECONDS = 30.0
_POOL_TIMEOUT_SECONDS = 10.0
_MAX_PREFLIGHT_ERROR_BODY_BYTES = 64 * 1024


def stream_read_timeout_seconds(app_max_execution_time: float) -> float:
    """Keep transport reads alive until the application deadline can stop the Run."""
    return float(app_max_execution_time) + _STREAM_READ_TIMEOUT_BUFFER_SECONDS


def _build_client(read_timeout_seconds: float) -> httpx.Client:
    return httpx.Client(
        trust_env=False,
        timeout=httpx.Timeout(
            connect=_CONNECT_TIMEOUT_SECONDS,
            read=read_timeout_seconds,
            write=_WRITE_TIMEOUT_SECONDS,
            pool=_POOL_TIMEOUT_SECONDS,
        ),
        limits=httpx.Limits(max_keepalive_connections=20, max_connections=50),
    )


class NodeHttpStream:
    """Already-open response whose status was checked before body iteration."""

    def __init__(self, context: Any, response: httpx.Response) -> None:
        self._context = context
        self._response = response
        self._closed = False

    @property
    def run_id(self) -> str | None:
        return self._response.headers.get("X-Run-ID")

    def __iter__(self) -> Iterator[bytes]:
        try:
            yield from self._response.iter_bytes()
        except httpx.RemoteProtocolError:
            logger.debug("Upstream closed the events stream mid-body; ending cleanly")
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._context.__exit__(None, None, None)


class NodeHttpTransport:
    """Synchronous gevent-friendly transport that talks to a Node Agent over HTTP."""

    def __init__(
        self,
        *,
        control_token: str | None = None,
        client: httpx.Client | None = None,
        app_max_execution_time: float | None = None,
    ) -> None:
        if control_token is None:
            from configs import dify_config

            control_token = dify_config.AGENT_NODE_CONTROL_TOKEN
        if not control_token:
            raise ValueError("AGENT_NODE_CONTROL_TOKEN is required for Node control-plane requests")
        self._headers = {"Authorization": f"Bearer {control_token}"}
        if client is not None:
            self._client = client
        else:
            if app_max_execution_time is None:
                from configs import dify_config

                app_max_execution_time = float(dify_config.APP_MAX_EXECUTION_TIME)
            read_timeout = stream_read_timeout_seconds(app_max_execution_time)
            self._client = get_pooled_http_client(
                f"agent_node:{read_timeout}",
                lambda: _build_client(read_timeout),
            )

    def open_post_stream(self, url: str, json: dict[str, Any]) -> NodeHttpStream:
        """Open a POST SSE connection and validate status before body iteration."""
        context = self._client.stream("POST", url, json=json, headers=self._headers)
        response = context.__enter__()
        try:
            if response.is_error:
                response.read()
            _raise_streaming_container_gone_if_signalled(response)
            response.raise_for_status()
        except BaseException:
            context.__exit__(None, None, None)
            raise
        return NodeHttpStream(context, response)

    def stream_post(self, url: str, json: dict[str, Any]) -> Iterator[bytes]:
        """POST and yield the response body chunk-by-chunk, unmodified.

        The stream is opened inside the generator and closed in ``finally`` so the
        pooled connection is released even if the consumer stops early. Bytes are
        forwarded verbatim — decoding or line-splitting is the Console layer's job.

        An upstream close mid-body (``RemoteProtocolError`` — the container was
        destroyed on a config-save rebuild, or the Runner went away) is a normal
        end-of-stream for an SSE proxy, not a fault: yield what arrived and stop,
        so the Console does not turn it into a 500.
        """
        with self._client.stream("POST", url, json=json, headers=self._headers) as response:
            response.raise_for_status()
            try:
                yield from response.iter_bytes()
            except httpx.RemoteProtocolError:
                logger.debug("Upstream closed the stream mid-body (POST %s); ending cleanly", url)

    def stream_get(self, url: str) -> Iterator[bytes]:
        """GET and yield the SSE body chunk-by-chunk (session-level events channel).

        Same verbatim, connection-released-on-close contract as ``stream_post``;
        used for the long-lived ``.../events`` stream which takes no request body.

        A ``RemoteProtocolError`` here is expected and benign: the events channel
        is long-lived, so a container teardown (config-save rebuild) or node restart
        cuts the body before it "completes". For an SSE proxy that is a normal
        end-of-stream — deliver the frames received so far and stop, letting the
        browser's events channel see onDone and reconnect, rather than surfacing a
        500 Internal Server Error.
        """
        with self._client.stream("GET", url, headers=self._headers) as response:
            response.raise_for_status()
            try:
                yield from response.iter_bytes()
            except httpx.RemoteProtocolError:
                logger.debug("Upstream closed the events stream mid-body (GET %s); ending cleanly", url)

    def open_get_stream(self, url: str, headers: dict[str, str] | None = None) -> NodeHttpStream:
        """Open the SSE GET connection and check its status BEFORE any body read.

        Unlike ``stream_get`` (a lazy generator whose HTTP request only fires on
        first iteration), this performs the Node round-trip synchronously: the
        response context is entered, a ``409 runner_container_gone`` is translated
        to the domain fault, and any other non-2xx raises here — so the caller can
        map the fault to an HTTP status BEFORE a streaming ``Response`` is built.
        The returned handle then iterates the already-open body verbatim (first
        frame intact) and releases the connection on close/exhaustion. The context
        is closed here if the pre-flight check fails, so a rejected open leaks nothing.
        """
        merged = dict(self._headers)
        if headers:
            merged.update(headers)
        context = self._client.stream("GET", url, headers=merged)
        response = context.__enter__()
        try:
            if response.is_error:
                response.read()
            _raise_streaming_container_gone_if_signalled(response)
            response.raise_for_status()
        except BaseException:
            context.__exit__(None, None, None)
            raise
        return NodeHttpStream(context, response)

    def post(self, url: str, json: dict[str, Any]) -> dict[str, Any]:
        response = self._client.post(url, json=json, headers=self._headers)
        _raise_container_gone_if_signalled(response)
        _raise_lifecycle_fault_if_signalled(response, url)
        response.raise_for_status()
        return response.json()

    def get(self, url: str) -> Any:
        response = self._client.get(url, headers=self._headers)
        _raise_container_gone_if_signalled(response)
        response.raise_for_status()
        return response.json()

    def get_raw(self, url: str, *, if_none_match: str | None = None) -> httpx.Response:
        headers = dict(self._headers)
        if if_none_match:
            headers["If-None-Match"] = if_none_match
        response = self._client.get(url, headers=headers)
        _raise_container_gone_if_signalled(response)
        if response.status_code != 304:
            response.raise_for_status()
        return response

    def put(self, url: str, json: dict[str, Any]) -> Any:
        response = self._client.put(url, json=json, headers=self._headers)
        _raise_container_gone_if_signalled(response)
        response.raise_for_status()
        return response.json()

    def delete(self, url: str) -> Any:
        response = self._client.delete(url, headers=self._headers)
        _raise_container_gone_if_signalled(response)
        response.raise_for_status()
        return response.json()

    def upload(self, url: str, filename: str, content: bytes, *, media_type: str | None = None) -> dict[str, Any]:
        file_value = (filename, content, media_type) if media_type else (filename, content)
        response = self._client.post(url, files={"file": file_value}, headers=self._headers)
        _raise_container_gone_if_signalled(response)
        response.raise_for_status()
        return response.json()


def _raise_streaming_container_gone_if_signalled(response: httpx.Response) -> None:
    """Read only a streaming 409 error body before checking its node error code."""
    if response.status_code != 409:
        return

    body = bytearray()
    try:
        for chunk in response.iter_bytes():
            remaining = _MAX_PREFLIGHT_ERROR_BODY_BYTES - len(body)
            if remaining <= 0:
                break
            body.extend(chunk[:remaining])
            if len(chunk) > remaining:
                break
        payload = json.loads(body)
    except (httpx.HTTPError, UnicodeDecodeError, json.JSONDecodeError, TypeError):
        return

    if isinstance(payload, dict) and payload.get("code") == RunnerContainerGone.code:
        raise RunnerContainerGone(response.request.url.path if response.request else "")


def _raise_container_gone_if_signalled(response: httpx.Response) -> None:
    """Translate the node's 409 ``runner_container_gone`` into a domain exception.

    The node answers this when a serviceable app's container is physically gone
    (removed out-of-band while the node kept running). Raising the domain
    ``RunnerContainerGone`` here — at the transport boundary that already speaks
    httpx — lets the Console gateway and controller catch a clean signal and stay
    httpx-agnostic. Any other status (including a different 409 code) falls through
    to ``raise_for_status`` unchanged.
    """
    if response.status_code != 409:
        return
    try:
        code = response.json().get("code")
    except Exception:
        return
    if code == RunnerContainerGone.code:
        raise RunnerContainerGone(response.request.url.path if response.request else "")


def _raise_lifecycle_fault_if_signalled(response: httpx.Response, url: str) -> None:
    """Translate node lifecycle rejections (ensure/destroy/recreate) into domain faults.

    Only lifecycle endpoints classify: other console POSTs (messages/stop/set_model/
    workspace…) carry their own 400/409 codes and must keep raising the raw
    ``HTTPStatusError``. ``runner_container_gone`` was already checked first, so a
    surviving 409 here is either a superseded operation or an unknown instance.
    """
    if response.status_code not in (400, 409) or not url.endswith(_LIFECYCLE_PATH_SUFFIXES):
        return
    try:
        code = response.json().get("code")
    except Exception:
        return
    if not isinstance(code, str):
        return
    path = response.request.url.path if response.request else ""
    if code in _CONFIG_FAULT_CODES:
        raise NodeConfigFault(code, path)
    if code in _STALE_OPERATION_CODES:
        raise NodeStaleOperation(code, path)
