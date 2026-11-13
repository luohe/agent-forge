"""Unit tests for NodeHttpTransport (Task 14) — the Console→Node gevent transport.

A real ``httpx.Client`` is driven by ``httpx.MockTransport`` so the assertions
cover the transport's own behavior (verbatim byte streaming, JSON relay, multipart
upload) without a live node. The client is injected, so no pooled global is touched.
"""

from __future__ import annotations

import json

import httpx
import pytest

from core.agent_sdk.adapters.node_http_transport import NodeHttpTransport, stream_read_timeout_seconds


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_stream_read_timeout_is_derived_from_execution_deadline() -> None:
    assert stream_read_timeout_seconds(37) == 97.0


def test_control_token_is_required_when_config_has_no_safe_default(monkeypatch) -> None:
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_TOKEN", "")
    with pytest.raises(ValueError, match="AGENT_NODE_CONTROL_TOKEN"):
        NodeHttpTransport(client=_client(lambda _request: httpx.Response(200)))


def test_all_transport_methods_send_control_plane_bearer() -> None:
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("Authorization"))
        if request.url.path.endswith("/stream"):
            return httpx.Response(200, stream=httpx.ByteStream(b""))
        return httpx.Response(200, json={})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    list(transport.stream_get("http://node/stream"))
    list(transport.stream_post("http://node/stream", {}))
    transport.post("http://node/post", {})
    transport.get("http://node/get")
    transport.put("http://node/put", {})
    transport.delete("http://node/delete")
    transport.upload("http://node/upload", "x.txt", b"x")

    assert seen == ["Bearer control-secret"] * 7


def test_stream_post_yields_bytes_verbatim() -> None:
    frames = [
        b'data: {"event":"message_accepted","sequence":0}\n\n',
        b'data: {"event":"message_end","code":"completed","sequence":1}\n\n',
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert json.loads(request.content) == {"text": "hi"}
        return httpx.Response(200, stream=httpx.ByteStream(b"".join(frames)))

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    chunks = list(transport.stream_post("http://node/nodes/apps/a/sessions/s/messages", {"text": "hi"}))

    # Bytes are forwarded unaltered — no decoding, no data: stripping, no re-framing.
    assert b"".join(chunks) == b"".join(frames)


def test_open_post_stream_eagerly_checks_status_and_preserves_run_id() -> None:
    frames = b'data: {"event":"message_accepted","run_id":"run-1"}\n\n'

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"X-Run-ID": "run-1"}, stream=httpx.ByteStream(frames))

    stream = NodeHttpTransport(control_token="control-secret", client=_client(handler)).open_post_stream(
        "http://node/runs", {"text": "hi"}
    )
    assert stream.run_id == "run-1"
    assert b"".join(stream) == frames


def test_open_post_stream_closes_upstream_when_consumer_disconnects() -> None:
    closed: list[bool] = []

    class _TrackedStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"first"
            yield b"second"

        def close(self) -> None:
            closed.append(True)

    transport = NodeHttpTransport(
        control_token="control-secret", client=_client(lambda _request: httpx.Response(200, stream=_TrackedStream()))
    )
    stream = transport.open_post_stream("http://node/runs", {})
    assert next(iter(stream)) == b"first"
    stream.close()
    assert closed == [True]


def test_open_post_stream_buffers_non_2xx_body_for_error_translation() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, stream=httpx.ByteStream(b'{"code":"runner_start_failed"}'))

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        transport.open_post_stream("http://node/runs", {})

    assert excinfo.value.response.json() == {"code": "runner_start_failed"}


def test_stream_post_raises_on_non_2xx() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"code": "app_instance_unavailable"})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        list(transport.stream_post("http://node/x", {}))
    assert excinfo.value.response.status_code == 503


def test_post_returns_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert json.loads(request.content) == {}
        return httpx.Response(200, json={"accepted": True})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    assert transport.post("http://node/nodes/apps/a/sessions/s/stop", {}) == {"accepted": True}


def test_post_raises_container_gone_on_409_runner_container_gone() -> None:
    # The node answers 409 {"code":"runner_container_gone"} when a serviceable
    # app's container is physically gone (removed out-of-band). Translate that wire
    # code into the RunnerContainerGone domain exception AT THE TRANSPORT BOUNDARY,
    # so the Console gateway/controller catch a clean domain signal (and stay
    # httpx-agnostic) rather than sniffing a raw HTTPStatusError body.
    from core.agent_sdk.exceptions import RunnerContainerGone

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"code": "runner_container_gone"})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    with pytest.raises(RunnerContainerGone):
        transport.post("http://node/nodes/apps/a/sessions/s/messages", {"text": "hi"})


def test_get_raises_container_gone_on_409_runner_container_gone() -> None:
    # The detail probe's history read (GET) is also a liveness probe: the same 409
    # must translate to RunnerContainerGone so the Console detail endpoint can heal.
    from core.agent_sdk.exceptions import RunnerContainerGone

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"code": "runner_container_gone"})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    with pytest.raises(RunnerContainerGone):
        transport.get("http://node/nodes/apps/a/sessions/s/messages")


def test_post_other_409_still_raises_httpx_status_error() -> None:
    # A different 409 code (or none) is NOT container-gone — it must keep its raw
    # HTTPStatusError so existing handling (and the generic error path) is intact.
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"code": "app_instance_unavailable"})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        transport.post("http://node/x", {})
    assert excinfo.value.response.status_code == 409


def test_get_returns_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        return httpx.Response(200, json=[{"session_id": "s1"}])

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    assert transport.get("http://node/nodes/apps/a/sessions") == [{"session_id": "s1"}]


def test_get_raw_preserves_bytes_headers_and_not_modified() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("if-none-match") == '"rev-1"':
            return httpx.Response(304, headers={"ETag": '"rev-1"'})
        return httpx.Response(200, content=b"\x00raw", headers={"Content-Type": "application/octet-stream"})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    response = transport.get_raw("http://node/workspace/raw")
    not_modified = transport.get_raw("http://node/workspace/raw", if_none_match='"rev-1"')

    assert response.content == b"\x00raw"
    assert response.headers["content-type"] == "application/octet-stream"
    assert not_modified.status_code == 304


def test_put_sends_json_and_returns_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "PUT"
        assert json.loads(request.content) == {"path": "src/main.py", "content": "hello"}
        return httpx.Response(200, json={"path": "src/main.py"})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    assert transport.put("http://node/workspace/file", {"path": "src/main.py", "content": "hello"}) == {
        "path": "src/main.py"
    }


def test_delete_returns_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "DELETE"
        return httpx.Response(200, json={"deleted": True})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    assert transport.delete("http://node/workspace/file?path=src%2Fmain.py") == {"deleted": True}


def test_put_and_delete_translate_container_gone() -> None:
    from core.agent_sdk.exceptions import RunnerContainerGone

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"code": "runner_container_gone"})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    with pytest.raises(RunnerContainerGone):
        transport.put("http://node/workspace/file", {})
    with pytest.raises(RunnerContainerGone):
        transport.delete("http://node/workspace/file")


def test_upload_sends_multipart_file_field() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        content_type = request.headers.get("content-type", "")
        seen["multipart"] = content_type.startswith("multipart/form-data")
        seen["has_filename"] = b'filename="doc.txt"' in request.content
        seen["has_content"] = b"payload-bytes" in request.content
        return httpx.Response(200, json={"path": "workspace/uploads/doc.txt", "name": "doc.txt"})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    result = transport.upload("http://node/nodes/apps/a/files", "doc.txt", b"payload-bytes")

    assert seen == {"multipart": True, "has_filename": True, "has_content": True}
    assert result["name"] == "doc.txt"


def test_upload_forwards_declared_media_type() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert b"Content-Type: application/pdf" in request.content
        return httpx.Response(200, json={"name": "report.pdf"})

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    result = transport.upload("http://node/attachments/uploads", "report.pdf", b"%PDF", media_type="application/pdf")

    assert result["name"] == "report.pdf"


def test_open_get_stream_reads_streaming_409_body_and_closes_context() -> None:
    from core.agent_sdk.exceptions import RunnerContainerGone

    iterated: list[bool] = []
    closed: list[bool] = []

    class _UnreadErrorStream(httpx.SyncByteStream):
        def __iter__(self):
            iterated.append(True)
            yield b'{"code":"runner_container_gone"}'

        def close(self) -> None:
            closed.append(True)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, stream=_UnreadErrorStream())

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))

    with pytest.raises(RunnerContainerGone):
        transport.open_get_stream("http://node/nodes/apps/a/sessions/s/events")

    assert iterated == [True]
    assert closed == [True]


def test_open_get_stream_preserves_first_frame_and_close_propagates() -> None:
    iterated: list[bool] = []
    closed: list[bool] = []

    class _TrackedStream(httpx.SyncByteStream):
        def __iter__(self):
            iterated.append(True)
            yield b": ping\n\n"
            yield b'data: {"event":"message","answer":"first"}\n\n'

        def close(self) -> None:
            closed.append(True)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_TrackedStream())

    subscription = NodeHttpTransport(control_token="control-secret", client=_client(handler)).open_get_stream(
        "http://node/nodes/apps/a/sessions/s/events"
    )
    assert iterated == []
    iterator = iter(subscription)

    assert next(iterator) == b": ping\n\n"
    assert iterated == [True]
    subscription.close()
    assert closed == [True]


def test_stream_get_ends_cleanly_when_upstream_closes_mid_stream() -> None:
    # A config-save rebuild destroys the container mid-stream, so the Node→Runner
    # events SSE is cut off before its (endless) body completes: httpx raises
    # RemoteProtocolError ("incomplete chunked read"). For an SSE proxy that is a
    # normal end-of-stream (like a client disconnect), NOT a 500 — the frames
    # emitted so far must be delivered and the generator must end cleanly so the
    # browser's events channel sees onDone and reconnects, rather than the error
    # bubbling up as an Internal Server Error.
    frames = [
        b'data: {"event":"message","answer":"partial","sequence":0}\n\n',
        b'data: {"event":"error","code":"agent_stopped","sequence":1}\n\n',
    ]

    class _CutStream(httpx.SyncByteStream):
        def __iter__(self):
            yield from frames
            raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")

        def close(self) -> None:
            pass

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_CutStream())

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    # The generator must yield the frames received before the cut and then STOP,
    # without propagating RemoteProtocolError.
    chunks = list(transport.stream_get("http://node/nodes/apps/a/sessions/s/events"))
    assert b"".join(chunks) == b"".join(frames)


def test_stream_post_closes_response_after_consumption() -> None:
    # Draining the generator must complete without leaking the connection; a second
    # independent stream reusing the same client proves the first was released.
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=httpx.ByteStream(b"data: {}\n\n"))

    transport = NodeHttpTransport(control_token="control-secret", client=_client(handler))
    assert b"".join(transport.stream_post("http://node/x", {})) == b"data: {}\n\n"
    assert b"".join(transport.stream_post("http://node/y", {})) == b"data: {}\n\n"


# --- lifecycle fault classification (wire code → domain exception) ----------


def _lifecycle_response(status: int, code: str, path: str) -> httpx.Response:
    return httpx.Response(status, json={"code": code}, request=httpx.Request("POST", f"http://node{path}"))


def test_lifecycle_fault_config_codes_raise_node_config_fault() -> None:
    from core.agent_sdk.adapters.node_http_transport import _raise_lifecycle_fault_if_signalled
    from core.agent_sdk.exceptions import NodeConfigFault

    for code in ("invalid_lifecycle_body", "forbidden_runtime_env", "invalid_runtime_role", "invalid_data_path"):
        url = "http://node/nodes/apps/a/roles/preview/ensure"
        response = _lifecycle_response(400, code, "/nodes/apps/a/roles/preview/ensure")
        with pytest.raises(NodeConfigFault) as excinfo:
            _raise_lifecycle_fault_if_signalled(response, url)
        assert excinfo.value.code == code
        assert excinfo.value.path == "/nodes/apps/a/roles/preview/ensure"


def test_lifecycle_fault_stale_codes_raise_node_stale_operation() -> None:
    from core.agent_sdk.adapters.node_http_transport import _raise_lifecycle_fault_if_signalled
    from core.agent_sdk.exceptions import NodeStaleOperation

    for code in ("runtime_identity_conflict", "stale_runtime_instance"):
        url = "http://node/nodes/apps/a/roles/preview/destroy"
        response = _lifecycle_response(409, code, "/nodes/apps/a/roles/preview/destroy")
        with pytest.raises(NodeStaleOperation) as excinfo:
            _raise_lifecycle_fault_if_signalled(response, url)
        assert excinfo.value.code == code


def test_lifecycle_fault_ignores_non_lifecycle_path_and_unknown_codes() -> None:
    from core.agent_sdk.adapters.node_http_transport import _raise_lifecycle_fault_if_signalled

    # A config-fault code on a NON-lifecycle path (messages/workspace) must not
    # classify — those carry their own 400/409 semantics.
    response = _lifecycle_response(400, "invalid_data_path", "/nodes/apps/a/sessions/s/messages")
    assert _raise_lifecycle_fault_if_signalled(response, "http://node/nodes/apps/a/sessions/s/messages") is None

    # A 409 that is neither stale nor config-fault (transient) must not classify.
    response = _lifecycle_response(409, "app_instance_unavailable", "/nodes/apps/a/roles/preview/ensure")
    assert _raise_lifecycle_fault_if_signalled(response, "http://node/nodes/apps/a/roles/preview/ensure") is None

    # Non-400/409 statuses (transient 5xx, runner_starting) must not classify.
    response = _lifecycle_response(500, "invalid_data_path", "/nodes/apps/a/roles/preview/ensure")
    assert _raise_lifecycle_fault_if_signalled(response, "http://node/nodes/apps/a/roles/preview/ensure") is None

    # A non-JSON or code-less 409 body must not classify (stays a raw HTTPStatusError).
    response = httpx.Response(409, request=httpx.Request("POST", "http://node/nodes/apps/a/roles/preview/ensure"))
    assert _raise_lifecycle_fault_if_signalled(response, "http://node/nodes/apps/a/roles/preview/ensure") is None
