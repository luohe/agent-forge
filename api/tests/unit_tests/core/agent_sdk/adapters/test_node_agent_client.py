"""Tests for NodeAgentClient (Task 10): the control-plane → Node Agent gateway.

The client streams Runner SSE through the Node Agent verbatim (no body parsing)
while sniffing the first ``sdk_session_id`` off the envelope for side-channel
back-fill. An injected transport yields canned SSE chunks so streaming, the
sniff, and non-stream calls are asserted without a live Node Agent.
"""

from __future__ import annotations

import pytest

from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole


class _RunStream:
    def __init__(self, chunks: list[bytes], run_id: str) -> None:
        self._chunks = chunks
        self.run_id = run_id
        self.closed = False

    def __iter__(self):
        yield from self._chunks

    def close(self) -> None:
        self.closed = True


class FakeTransport:
    """Fake HTTP transport: canned SSE stream + recorded non-stream calls."""

    def __init__(self, sse_lines: list[bytes] | None = None) -> None:
        self._sse_lines = sse_lines or []
        self.posted: list[tuple[str, dict]] = []
        self.get_calls: list[str] = []
        self.get_raw_calls: list[tuple[str, str | None]] = []
        self.get_stream_calls: list[str] = []
        self.put_calls: list[tuple[str, dict]] = []
        self.delete_calls: list[str] = []
        self.uploaded: list[tuple[str, str, bytes]] = []

    def stream_post(self, url: str, json: dict):
        self.posted.append((url, json))
        yield from self._sse_lines

    def open_post_stream(self, url: str, json: dict):
        self.posted.append((url, json))
        return _RunStream(self._sse_lines, "run-1")

    def stream_get(self, url: str):
        self.get_stream_calls.append(url)
        yield from self._sse_lines

    def post(self, url: str, json: dict) -> dict:
        self.posted.append((url, json))
        return {"accepted": True}

    def get(self, url: str) -> object:
        self.get_calls.append(url)
        if url.endswith("/messages"):
            return [{"id": "u-1", "role": "user", "content": "hi"}]
        return [{"session_id": "s1", "title": "Chat", "updated_at": 10}]

    def get_raw(self, url: str, *, if_none_match: str | None = None):
        self.get_raw_calls.append((url, if_none_match))
        return object()

    def put(self, url: str, json: dict) -> dict:
        self.put_calls.append((url, json))
        return {"path": json["path"]}

    def delete(self, url: str) -> dict:
        self.delete_calls.append(url)
        return {"deleted": True}

    def upload(self, url: str, filename: str, content: bytes, *, media_type: str | None = None) -> dict:
        self.uploaded.append((url, filename, content, media_type))
        return {"path": f"uploads/{filename}", "name": filename, "size": len(content)}


def _client(transport) -> NodeAgentClient:
    return NodeAgentClient(transport=transport, node_url="http://10.0.0.1:8100")


def _key(role: RuntimeRole = RuntimeRole.PREVIEW) -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-1", role=role)


def test_open_event_stream_puts_actor_in_headers_and_not_the_url() -> None:
    seen: dict[str, object] = {}

    class _Subscription:
        def __iter__(self):
            yield b": ping\n\n"

        def close(self) -> None:
            return None

    def open_get_stream(url: str, headers: dict[str, str] | None = None):
        seen["url"] = url
        seen["headers"] = headers
        return _Subscription()

    transport = FakeTransport()
    transport.open_get_stream = open_get_stream  # type: ignore[attr-defined]

    _client(transport).open_event_stream(_key(), "s1", actor_type="account", actor_id="acc-1")

    assert seen["url"] == "http://10.0.0.1:8100/nodes/apps/app-1/roles/preview/sessions/s1/events"
    assert "actor" not in str(seen["url"])
    assert seen["headers"] == {"X-Dify-Actor-Type": "account", "X-Dify-Actor-Id": "acc-1"}


def test_open_event_stream_opens_transport_before_iteration_and_propagates_close() -> None:
    calls: list[str] = []

    class _Subscription:
        def __iter__(self):
            yield b": ping\n\n"

        def close(self) -> None:
            calls.append("close")

    transport = FakeTransport()
    subscription = _Subscription()
    transport.open_get_stream = lambda url: calls.append(url) or subscription  # type: ignore[attr-defined]
    client = _client(transport)

    opened = client.open_event_stream(_key(), "s1")

    assert calls == ["http://10.0.0.1:8100/nodes/apps/app-1/roles/preview/sessions/s1/events"]
    assert next(iter(opened)) == b": ping\n\n"
    opened.close()
    assert calls[-1] == "close"


def test_open_run_eagerly_opens_post_stream_and_preserves_run_id() -> None:
    frames = [b'data: {"event":"message_accepted","run_id":"run-1"}\n\n']
    transport = FakeTransport(sse_lines=frames)
    stream = _client(transport).open_run(_key(), "s1", {"text": "hi"})

    assert stream.run_id == "run-1"
    assert list(stream) == frames
    assert transport.posted == [
        ("http://10.0.0.1:8100/nodes/apps/app-1/roles/preview/sessions/s1/runs", {"text": "hi"})
    ]


def test_stream_events_forwards_sse_verbatim() -> None:
    lines = [
        b'data: {"event":"message_accepted","sdk_session_id":"sdk-xyz","run_id":"r1","sequence":0}\n\n',
        b'data: {"event":"message","answer":"hi","sequence":1}\n\n',
        b'data: {"event":"message_end","code":"completed","sequence":2}\n\n',
    ]
    transport = FakeTransport(sse_lines=lines)
    client = _client(transport)
    out = list(client.stream_events(_key(), "s1"))
    assert out == lines  # bytes forwarded unchanged
    assert transport.get_stream_calls[0].endswith("/nodes/apps/app-1/roles/preview/sessions/s1/events")


def test_stream_events_sniffs_sdk_session_id() -> None:
    lines = [
        b'data: {"event":"message_accepted","sdk_session_id":"sdk-xyz","sequence":0}\n\n',
        b'data: {"event":"message_end","sequence":1}\n\n',
    ]
    transport = FakeTransport(sse_lines=lines)
    client = _client(transport)
    sniffed: list[str] = []
    for _ in client.stream_events(_key(), "s1", on_sdk_session_id=sniffed.append):
        pass
    assert sniffed == ["sdk-xyz"]  # sniffed once, off the first envelope that carries it


def test_stream_events_sniff_survives_malformed_line() -> None:
    lines = [
        b": ping\n\n",
        b"data: not-json\n\n",
        b'data: {"event":"message_accepted","sdk_session_id":"sdk-1"}\n\n',
    ]
    transport = FakeTransport(sse_lines=lines)
    client = _client(transport)
    sniffed: list[str] = []
    out = list(client.stream_events(_key(), "s1", on_sdk_session_id=sniffed.append))
    assert out == lines  # still forwarded verbatim, malformed line included
    assert sniffed == ["sdk-1"]  # malformed/comment lines are skipped, not fatal


@pytest.mark.parametrize("role", [RuntimeRole.PREVIEW, RuntimeRole.PUBLISHED])
def test_inject_message_posts_with_runtime_fence_and_returns_ack(role: RuntimeRole) -> None:
    transport = FakeTransport()
    client = _client(transport)

    result = client.inject_message(
        _key(role),
        "s1",
        {"text": "hi"},
        instance_id="instance-1",
        generation=3,
    )

    assert result == {"accepted": True}
    assert transport.posted[0][0].endswith(
        f"/nodes/apps/app-1/roles/{role.value}/sessions/s1/messages?instance_id=instance-1&generation=3"
    )
    assert transport.posted[0][1] == {"text": "hi"}


def test_stop_posts_control_call() -> None:
    transport = FakeTransport()
    client = _client(transport)
    result = client.stop(_key(), "s1", run_id="run-1", client_message_id="message-1")
    assert result == {"accepted": True}
    assert transport.posted[0][0].endswith("/nodes/apps/app-1/roles/preview/sessions/s1/stop")
    assert transport.posted[0][1] == {"client_message_id": "message-1", "run_id": "run-1"}


def test_ensure_posts_to_ensure_endpoint() -> None:
    transport = FakeTransport()
    client = _client(transport)
    result = client.ensure(_key(), instance_id="instance-1", generation=3, local_data_path="/data/preview/app-1")
    assert result == {"accepted": True}
    assert transport.posted[0][0].endswith("/nodes/apps/app-1/roles/preview/ensure")
    assert transport.posted[0][1] == {
        "instance_id": "instance-1",
        "generation": 3,
        "local_data_path": "/data/preview/app-1",
    }


def test_ensure_forwards_runtime_env_in_body() -> None:
    transport = FakeTransport()
    client = _client(transport)
    env = {"AGENT_RUNNER_MODEL": "claude-opus-4-5", "ANTHROPIC_API_KEY": "sk-x"}
    result = client.ensure(
        _key(),
        instance_id="instance-1",
        generation=3,
        local_data_path="/data/preview/app-1",
        runtime_env=env,
    )
    assert result == {"accepted": True}
    assert transport.posted[0][0].endswith("/nodes/apps/app-1/roles/preview/ensure")
    assert transport.posted[0][1] == {
        "instance_id": "instance-1",
        "generation": 3,
        "local_data_path": "/data/preview/app-1",
        "runtime_env": env,
    }


def test_destroy_posts_to_destroy_endpoint() -> None:
    transport = FakeTransport()
    client = _client(transport)
    result = client.destroy(_key(), instance_id="instance-1", generation=3, local_data_path="/data/preview/app-1")
    assert result == {"accepted": True}
    assert transport.posted[0][0].endswith("/nodes/apps/app-1/roles/preview/destroy")
    assert transport.posted[0][1] == {
        "instance_id": "instance-1",
        "generation": 3,
        "local_data_path": "/data/preview/app-1",
    }


def test_recreate_posts_to_recreate_endpoint() -> None:
    transport = FakeTransport()
    client = _client(transport)
    result = client.recreate(_key(), instance_id="instance-1", generation=3)
    assert result == {"accepted": True}
    # Rebuild path: hits /recreate (container-only teardown), NOT /destroy (which
    # rmtrees the persistent data dir).
    assert transport.posted[0][0].endswith("/nodes/apps/app-1/roles/preview/recreate")
    assert transport.posted[0][1] == {"instance_id": "instance-1", "generation": 3}


def test_list_and_get_are_non_stream() -> None:
    transport = FakeTransport()
    client = _client(transport)
    sessions = client.list_sessions(_key())
    assert sessions[0]["session_id"] == "s1"
    messages = client.get_messages(_key(), "s1")
    assert messages[0]["id"] == "u-1"


def test_workspace_methods_include_runtime_identity_and_encode_paths() -> None:
    transport = FakeTransport()
    client = _client(transport)
    identity = {"instance_id": "instance-1", "generation": 3}

    client.list_workspace_entries(_key(), "目录/a #&", **identity)
    client.read_workspace_file(_key(), "目录/a #&.txt", **identity)
    client.read_workspace_file_raw(_key(), "目录/raw #&.bin", if_none_match='"rev-1"', **identity)
    client.write_workspace_file(_key(), "src/main.py", "hello", create_only=True, expected_revision="rev-1", **identity)
    client.create_workspace_directory(_key(), "src/lib", parents=True, **identity)
    client.delete_workspace_file(_key(), "src/main.py", **identity)
    client.delete_workspace_directory(_key(), "src", recursive=True, **identity)
    client.rename_workspace_entry(_key(), "src/a.py", "b.py", overwrite=True, **identity)
    client.move_workspace_entry(_key(), "src/b.py", "dst/b.py", overwrite=True, **identity)

    assert "path=%E7%9B%AE%E5%BD%95%2Fa+%23%26" in transport.get_calls[0]
    assert "path=%E7%9B%AE%E5%BD%95%2Fa+%23%26.txt" in transport.get_calls[1]
    assert all("instance_id=instance-1&generation=3" in url for url in transport.get_calls)
    assert "path=%E7%9B%AE%E5%BD%95%2Fraw+%23%26.bin" in transport.get_raw_calls[0][0]
    assert transport.get_raw_calls[0][1] == '"rev-1"'
    assert transport.put_calls == [
        (
            "http://10.0.0.1:8100/nodes/apps/app-1/roles/preview/workspace/file?instance_id=instance-1&generation=3",
            {
                "path": "src/main.py",
                "content": "hello",
                "create_only": True,
                "expected_revision": "rev-1",
            },
        )
    ]
    assert len(transport.delete_calls) == 2
    assert transport.posted[-3][1] == {"path": "src/lib", "parents": True}
    assert transport.posted[-2][1] == {"path": "src/a.py", "new_name": "b.py", "overwrite": True}
    assert transport.posted[-1][1] == {
        "source": "src/b.py",
        "destination": "dst/b.py",
        "overwrite": True,
    }


def test_workspace_optional_mutations_default_to_false() -> None:
    transport = FakeTransport()
    client = _client(transport)
    identity = {"instance_id": "instance-1", "generation": 3}

    client.write_workspace_file(_key(), "note.txt", "hello", **identity)
    client.create_workspace_directory(_key(), "src", **identity)
    client.rename_workspace_entry(_key(), "note.txt", "renamed.txt", **identity)
    client.move_workspace_entry(_key(), "renamed.txt", "src/renamed.txt", **identity)

    assert transport.put_calls[0][1] == {
        "path": "note.txt",
        "content": "hello",
        "create_only": False,
    }
    assert transport.posted[-3][1] == {"path": "src", "parents": False}
    assert transport.posted[-2][1] == {"path": "note.txt", "new_name": "renamed.txt", "overwrite": False}
    assert transport.posted[-1][1] == {
        "source": "renamed.txt",
        "destination": "src/renamed.txt",
        "overwrite": False,
    }


def test_workspace_upload_includes_encoded_path_and_runtime_fence() -> None:
    transport = FakeTransport()
    client = _client(transport)

    result = client.upload_workspace_file(
        _key(), "目录/report #1.pdf", "report #1.pdf", b"bytes", instance_id="instance-1", generation=3
    )

    assert result["name"] == "report #1.pdf"
    url, filename, content, media_type = transport.uploaded[0]
    assert url.startswith("http://10.0.0.1:8100/nodes/apps/app-1/roles/preview/workspace/upload?")
    assert "instance_id=instance-1&generation=3" in url
    assert "path=%E7%9B%AE%E5%BD%95%2Freport+%231.pdf" in url
    assert (filename, content, media_type) == ("report #1.pdf", b"bytes", None)


def test_attachment_upload_uses_dedicated_route_and_trusted_scope() -> None:
    transport = FakeTransport()
    client = _client(transport)

    result = client.upload_attachment(
        _key(RuntimeRole.PUBLISHED),
        "report.pdf",
        "application/pdf",
        b"bytes",
        tenant_id="tenant-1",
        instance_id="instance-1",
        generation=3,
    )

    assert result["name"] == "report.pdf"
    url, filename, content, media_type = transport.uploaded[0]
    assert url.endswith(
        "/nodes/apps/app-1/roles/published/attachments/uploads?tenant_id=tenant-1&instance_id=instance-1&generation=3"
    )
    assert (filename, content, media_type) == ("report.pdf", b"bytes", "application/pdf")


def test_upload_relays_file() -> None:
    transport = FakeTransport()
    client = _client(transport)
    result = client.upload(_key(), "report.pdf", b"bytes", instance_id="instance-1", generation=3)
    assert result["name"] == "report.pdf"
    assert transport.uploaded[0][0].endswith(
        "/nodes/apps/app-1/roles/preview/files?instance_id=instance-1&generation=3"
    )
    assert transport.uploaded[0][1] == "report.pdf"


def test_resolve_interaction_posts_decision_to_runner() -> None:
    transport = FakeTransport()
    client = _client(transport)
    result = client.resolve_interaction(_key(), "s1", "ir-1", {"kind": "tool_permission", "behavior": "allow"})
    assert result == {"accepted": True}
    assert transport.posted[0][0].endswith("/nodes/apps/app-1/roles/preview/sessions/s1/interactions/ir-1/resolve")
    assert transport.posted[0][1] == {"kind": "tool_permission", "behavior": "allow"}


def test_set_permission_mode_posts_control_command() -> None:
    transport = FakeTransport()
    client = _client(transport)
    client.set_permission_mode(_key(), "s1", "acceptEdits", client_request_id="c1")
    assert transport.posted[0][0].endswith("/nodes/apps/app-1/roles/preview/sessions/s1/runtime/permission-mode")
    assert transport.posted[0][1] == {"client_request_id": "c1", "mode": "acceptEdits"}


def test_set_model_posts_control_command() -> None:
    transport = FakeTransport()
    client = _client(transport)
    client.set_model(_key(), "s1", "claude-opus-5", client_request_id="c1")
    assert transport.posted[0][0].endswith("/nodes/apps/app-1/roles/preview/sessions/s1/runtime/model")
    assert transport.posted[0][1] == {"client_request_id": "c1", "model": "claude-opus-5"}
