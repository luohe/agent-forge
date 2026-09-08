"""NodeAgentClient — control-plane → Node Agent gateway (Task 10, contract §4).

The Console API reaches a bound node's Node Agent over the internal network. This
client is a transport gateway (PoEAA Gateway): it forwards message SSE
byte-for-byte (never parsing the body — the Node Agent already normalized it) and
relays stop/list/get/upload as plain calls. Its one side effect on the stream is a
best-effort *sniff* of the first ``sdk_session_id`` off the SSE envelope so the
control plane can back-fill it (G-7) without touching the byte stream.

The HTTP transport is injected so this stays unit-testable and framework-neutral;
in production it is a gevent-friendly streaming client (Console API runs on
gevent, G-5) targeting the node's internal URL — no asyncio loop here.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any, Protocol


class _EventStream(Protocol):
    def __iter__(self) -> Iterator[bytes]: ...
    def close(self) -> None: ...


class _Transport(Protocol):
    def stream_post(self, url: str, json: dict[str, Any]) -> Iterator[bytes]: ...
    def stream_get(self, url: str) -> Iterator[bytes]: ...
    def open_get_stream(self, url: str) -> _EventStream: ...
    def post(self, url: str, json: dict[str, Any]) -> dict[str, Any]: ...
    def get(self, url: str) -> Any: ...
    def upload(self, url: str, filename: str, content: bytes) -> dict[str, Any]: ...


class NodeAgentClient:
    """Streams and relays Node Agent traffic; sniffs sdk_session_id off the SSE."""

    def __init__(self, *, transport: _Transport, node_url: str) -> None:
        self._transport = transport
        self._base = node_url.rstrip("/")

    def _url(self, app_id: str, suffix: str = "") -> str:
        return f"{self._base}/nodes/apps/{app_id}{suffix}"

    def inject_message(self, app_id: str, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Inject a message into the session (returns the ack); events flow on stream_events."""
        return self._transport.post(self._url(app_id, f"/sessions/{session_id}/messages"), body)

    def stream_events(
        self,
        app_id: str,
        session_id: str,
        *,
        on_sdk_session_id: Callable[[str], None] | None = None,
    ) -> Iterator[bytes]:
        """Forward the Node Agent's session-level events SSE verbatim (GET).

        Sniffs ``sdk_session_id`` off the first envelope that carries one (G-7),
        exactly like the old message stream did — the events channel is now the
        single stream where envelopes flow. A comment/malformed line is skipped,
        never fatal, never alters what is forwarded.
        """
        url = self._url(app_id, f"/sessions/{session_id}/events")
        sniffed = False
        for chunk in self._transport.stream_get(url):
            if not sniffed and on_sdk_session_id is not None:
                sniffed = self._maybe_sniff(chunk, on_sdk_session_id)
            yield chunk

    def open_event_stream(self, app_id: str, session_id: str) -> _EventStream:
        """Open the session events SSE, checking Node status before body iteration.

        Delegates to the transport's ``open_get_stream``, which performs the Node
        round-trip synchronously so a ``409 runner_container_gone`` (or any other
        non-2xx) surfaces here — before a streaming HTTP response is built for the
        browser — while the returned handle iterates the already-open body verbatim
        (first frame intact) and releases the connection on close.
        """
        return self._transport.open_get_stream(self._url(app_id, f"/sessions/{session_id}/events"))

    @staticmethod
    def _maybe_sniff(chunk: bytes, on_sdk_session_id: Callable[[str], None]) -> bool:
        """Return True once an sdk_session_id has been extracted and reported."""
        try:
            text = chunk.decode("utf-8", errors="ignore").strip()
        except Exception:
            return False
        if not text.startswith("data:"):
            return False
        try:
            payload = json.loads(text[len("data:") :].strip())
        except (ValueError, TypeError):
            return False
        sdk_session_id = payload.get("sdk_session_id") if isinstance(payload, dict) else None
        if isinstance(sdk_session_id, str) and sdk_session_id:
            on_sdk_session_id(sdk_session_id)
            return True
        return False

    def ensure(self, app_id: str, runtime_env: dict[str, str] | None = None) -> dict[str, Any]:
        """Ask the Node Agent to (re)build the App's container (cold-start).

        ``runtime_env`` is the per-agent env increment (resolved model / tenant
        credentials / declared vars) the control plane resolved for this App; it
        rides in the ensure body so the Node Agent injects it at container create
        time. Omitted (bare ensure) for lazy cold-start where no config is at hand.
        """
        body: dict[str, Any] = {"runtime_env": runtime_env} if runtime_env else {}
        return self._transport.post(self._url(app_id, "/ensure"), body)

    def destroy(self, app_id: str) -> dict[str, Any]:
        """Ask the Node Agent to tear down the App's container and local dir.

        This is the app-deletion path (removes the persistent data dir too). For a
        config-change rebuild use :meth:`recreate`, which keeps the data dir.
        """
        return self._transport.post(self._url(app_id, "/destroy"), {})

    def recreate(self, app_id: str) -> dict[str, Any]:
        """Ask the Node Agent to tear down the container but KEEP its data dir.

        Used to apply a config change: the container is torn down so the next
        ensure rebuilds it with fresh env, while workspace + claude/session
        transcripts (bind-mounted) survive.
        """
        return self._transport.post(self._url(app_id, "/recreate"), {})

    def stop(self, app_id: str, session_id: str) -> dict[str, Any]:
        return self._transport.post(self._url(app_id, f"/sessions/{session_id}/stop"), {})

    def list_sessions(self, app_id: str) -> Any:
        return self._transport.get(self._url(app_id, "/sessions"))

    def get_messages(self, app_id: str, session_id: str) -> Any:
        return self._transport.get(self._url(app_id, f"/sessions/{session_id}/messages"))

    def upload(self, app_id: str, filename: str, content: bytes) -> dict[str, Any]:
        return self._transport.upload(self._url(app_id, "/files"), filename, content)
