"""Unit tests for NodeHttpTransport (Task 14) — the Console→Node gevent transport.

A real ``httpx.Client`` is driven by ``httpx.MockTransport`` so the assertions
cover the transport's own behavior (verbatim byte streaming, JSON relay, multipart
upload) without a live node. The client is injected, so no pooled global is touched.
"""

from __future__ import annotations

import json

import httpx
import pytest

from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_stream_post_yields_bytes_verbatim() -> None:
    frames = [
        b'data: {"event":"message_accepted","sequence":0}\n\n',
        b'data: {"event":"message_end","code":"completed","sequence":1}\n\n',
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert json.loads(request.content) == {"text": "hi"}
        return httpx.Response(200, stream=httpx.ByteStream(b"".join(frames)))

    transport = NodeHttpTransport(client=_client(handler))
    chunks = list(transport.stream_post("http://node/nodes/apps/a/sessions/s/messages", {"text": "hi"}))

    # Bytes are forwarded unaltered — no decoding, no data: stripping, no re-framing.
    assert b"".join(chunks) == b"".join(frames)


def test_stream_post_raises_on_non_2xx() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"code": "app_instance_unavailable"})

    transport = NodeHttpTransport(client=_client(handler))
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        list(transport.stream_post("http://node/x", {}))
    assert excinfo.value.response.status_code == 503


def test_post_returns_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert json.loads(request.content) == {}
        return httpx.Response(200, json={"accepted": True})

    transport = NodeHttpTransport(client=_client(handler))
    assert transport.post("http://node/nodes/apps/a/sessions/s/stop", {}) == {"accepted": True}


def test_get_returns_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(200, json=[{"session_id": "s1"}])

    transport = NodeHttpTransport(client=_client(handler))
    assert transport.get("http://node/nodes/apps/a/sessions") == [{"session_id": "s1"}]


def test_upload_sends_multipart_file_field() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        content_type = request.headers.get("content-type", "")
        seen["multipart"] = content_type.startswith("multipart/form-data")
        seen["has_filename"] = b'filename="doc.txt"' in request.content
        seen["has_content"] = b"payload-bytes" in request.content
        return httpx.Response(200, json={"path": "workspace/uploads/doc.txt", "name": "doc.txt"})

    transport = NodeHttpTransport(client=_client(handler))
    result = transport.upload("http://node/nodes/apps/a/files", "doc.txt", b"payload-bytes")

    assert seen == {"multipart": True, "has_filename": True, "has_content": True}
    assert result["name"] == "doc.txt"


def test_stream_post_closes_response_after_consumption() -> None:
    # Draining the generator must complete without leaking the connection; a second
    # independent stream reusing the same client proves the first was released.
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=httpx.ByteStream(b"data: {}\n\n"))

    transport = NodeHttpTransport(client=_client(handler))
    assert b"".join(transport.stream_post("http://node/x", {})) == b"data: {}\n\n"
    assert b"".join(transport.stream_post("http://node/y", {})) == b"data: {}\n\n"
