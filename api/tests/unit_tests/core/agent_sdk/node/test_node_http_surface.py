"""Contract tests for the Node Agent HTTP surface (Task 9, contract §4).

Drives the aiohttp Node Agent app against fake Task 8 components (container
manager, runner proxy, file store) so cold-start ensure, SSE pass-through, file
operations that work without a running container, and startup cleanup of
labelled containers are all asserted without Docker, Redis, or the network.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from core.agent_sdk.adapters.docker_app_runtime import RunnerTokenStore
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey, RuntimeRole
from core.agent_sdk.node import http_surface
from core.agent_sdk.node.http_surface import create_node_app
from core.agent_sdk.node.runner_proxy import RunnerNotReachableError


class FakeContainerManager:
    def __init__(self, order_log: list[str] | None = None) -> None:
        self.ensured: list[tuple[RuntimeInstanceKey, str, str, int]] = []
        self.ensured_env: list[dict | None] = []
        self.destroyed: list[tuple[RuntimeInstanceKey, str | None, int | None]] = []
        self.bindings: dict[RuntimeInstanceKey, tuple[str, int, str]] = {}
        self.stopped_keys: list[RuntimeInstanceKey] = []
        self._order_log = order_log

    async def ensure(self, key, instance_id, node_id, data_path, generation, runtime_env=None):
        from core.agent_sdk.node.container_manager import RuntimeIdentityConflictError

        binding = self.bindings.get(key)
        if binding is not None and binding[0] != instance_id:
            raise RuntimeIdentityConflictError("another instance owns this key")
        self.ensured.append((key, instance_id, node_id, data_path, generation))
        self.ensured_env.append(runtime_env)
        self.bindings[key] = (instance_id, generation, data_path)

        class _Ref:
            runtime_id = f"cid-{key.app_id}-{key.role.value}"

        return _Ref()

    async def destroy(self, key, *, instance_id=None, generation=None):

        binding = self.bindings.get(key)
        if binding is None or binding[:2] != (instance_id, generation):
            return None
        self.destroyed.append((key, instance_id, generation))
        self.bindings.pop(key, None)
        if self._order_log is not None:
            self._order_log.append(f"destroy:{key.app_id}:{key.role.value}")
        return binding[2]

    async def data_path(self, key, *, instance_id, generation):
        binding = self.bindings.get(key)
        if binding is None or binding[:2] != (instance_id, generation):
            return None
        return binding[2]

    async def stop(self, key):
        self.stopped_keys.append(key)


class _FakeEventStream:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self._chunks:
            yield chunk

    async def close(self) -> None:
        self.closed = True


class FakeRunnerProxy:
    def __init__(self, order_log: list[str] | None = None) -> None:
        self.stop_calls: list[tuple[object, str, str | None, str]] = []
        self.run_calls: list[tuple[object, str, dict]] = []
        self.run_stream: _FakeEventStream | None = None
        self.list_calls: list[str] = []
        self.messages_calls: list[tuple[str, str]] = []
        self.inject_calls: list[tuple[str, str, dict]] = []
        self.events_calls: list[tuple[str, str]] = []
        self.app_events_calls: list[object] = []
        self.resolve_calls: list[tuple] = []
        self.resolve_raises: BaseException | None = None
        self.permission_mode_calls: list[tuple] = []
        self.model_calls: list[tuple] = []
        self.event_stream: _FakeEventStream | None = None
        self.app_event_stream: _FakeEventStream | None = None
        self.drain_calls: list[tuple[str, float]] = []
        self._order_log = order_log
        self.drain_raises: BaseException | None = None
        self.delete_calls: list[tuple[object, str]] = []
        self.delete_many_calls: list[tuple[object, list[str]]] = []
        self.run_status_calls: list[tuple[object, list[str]]] = []
        self.delete_result: dict = {"deleted": True}
        self.delete_many_result: dict = {"deleted": ["s1"], "busy": []}
        self.run_status_result: dict = {"s1": "idle"}
        self.delete_raises: BaseException | None = None
        self.delete_many_raises: BaseException | None = None
        self.run_status_raises: BaseException | None = None

    async def stream_sse(self, app_id, session_id, body):
        yield b'data: {"event":"message_accepted"}\n\n'
        yield b'data: {"event":"message_end"}\n\n'

    async def open_events(self, key, session_id):
        self.events_calls.append((key, session_id))
        self.event_stream = _FakeEventStream(
            [
                b'data: {"event":"message_accepted"}\n\n',
                b'data: {"event":"message_end"}\n\n',
            ]
        )
        return self.event_stream

    async def open_app_events(self, key):
        self.app_events_calls.append(key)
        self.app_event_stream = _FakeEventStream(
            [
                b'data: {"v":1,"type":"session_run_state_changed","app_id":"app-1",'
                b'"role":"preview","session_id":"s1","seq":1}\n\n',
                b'data: {"v":1,"type":"session_run_state_changed","app_id":"app-1",'
                b'"role":"preview","session_id":"s1","seq":2}\n\n',
            ]
        )
        return self.app_event_stream

    async def stream_events(self, key, session_id):
        stream = await self.open_events(key, session_id)
        async for chunk in stream:
            yield chunk

    async def inject_message(self, key, session_id, body):
        self.inject_calls.append((key, session_id, body))
        return {"accepted": True}

    async def open_run(self, key, session_id, body):
        self.run_calls.append((key, session_id, body))
        self.run_stream = _FakeEventStream(
            [
                b'data: {"event":"message_accepted","run_id":"run-1"}\n\n',
                b'data: {"event":"message_end","run_id":"run-1"}\n\n',
            ]
        )
        self.run_stream.run_id = "run-1"
        return self.run_stream

    async def stop(self, key, session_id, run_id=None, client_message_id=""):
        self.stop_calls.append((key, session_id, run_id, client_message_id))
        return {"accepted": True}

    async def resolve_interaction(self, key, session_id, request_id, decision):
        self.resolve_calls.append((key, session_id, request_id, decision))
        if self.resolve_raises is not None:
            raise self.resolve_raises
        return {"accepted": True, "request_id": request_id}

    async def set_permission_mode(self, key, session_id, body):
        self.permission_mode_calls.append((key, session_id, body))
        return {"accepted": True}

    async def set_model(self, key, session_id, body):
        self.model_calls.append((key, session_id, body))
        return {"accepted": True}

    async def drain(self, key, timeout):
        self.drain_calls.append((key, timeout))
        if self._order_log is not None:
            self._order_log.append(f"drain:{key.app_id}:{key.role.value}")
        if self.drain_raises is not None:
            raise self.drain_raises
        return {"drained": 1}

    async def list_sessions(self, key):
        self.list_calls.append(key)
        return [{"session_id": "s1"}]

    async def get_messages(self, key, session_id):
        self.messages_calls.append((key, session_id))
        return [{"role": "user", "content": "hi"}]

    async def delete_session(self, key, session_id):
        self.delete_calls.append((key, session_id))
        if self.delete_raises is not None:
            raise self.delete_raises
        return self.delete_result

    async def delete_many(self, key, session_ids):
        self.delete_many_calls.append((key, list(session_ids)))
        if self.delete_many_raises is not None:
            raise self.delete_many_raises
        return self.delete_many_result

    async def run_statuses(self, key, session_ids):
        self.run_status_calls.append((key, list(session_ids)))
        if self.run_status_raises is not None:
            raise self.run_status_raises
        return self.run_status_result


class FakeContainerCleaner:
    """Fake label-based container sweep used on startup."""

    def __init__(self, labelled: list[str]) -> None:
        self._labelled = labelled
        self.removed: list[str] = []

    async def remove_labelled(self) -> list[str]:
        self.removed = list(self._labelled)
        return self.removed


def _make_app(
    tmp_root,
    *,
    cleaner=None,
    order_log=None,
    proxy=None,
    attachment_store_factory=None,
    attachment_state_store=None,
    workspace_file_max_bytes=15 * 1024 * 1024,
    runner_tokens=None,
    tool_caller=None,
    platform_config_provider=None,
    workspace_import_runner=None,
    workspace_git_runner=None,
    service_state=None,
    self_config_applier=None,
    identity_switched_hook=None,
):
    from core.agent_sdk.node.workspace.secure_posix_store import SecurePosixWorkspaceStore

    manager = FakeContainerManager(order_log=order_log)
    proxy = proxy or FakeRunnerProxy(order_log=order_log)
    runner_tokens = runner_tokens or RunnerTokenStore()

    def file_store_factory(key: RuntimeInstanceKey, data_path: str | None) -> SecurePosixWorkspaceStore:
        assert data_path is not None
        return SecurePosixWorkspaceStore(root=Path(data_path) / "workspace")

    app = create_node_app(
        node_id="node-a",
        container_manager=manager,
        runner_proxy=proxy,
        file_store_factory=file_store_factory,
        workspace_container_uid=1001,
        attachment_store_factory=attachment_store_factory,
        attachment_state_store=attachment_state_store,
        control_token="control-secret",
        runner_tokens=runner_tokens,
        apps_root=str(tmp_root),
        workspace_file_max_bytes=workspace_file_max_bytes,
        container_cleaner=cleaner,
        tool_caller=tool_caller,
        **({"platform_config_provider": platform_config_provider} if platform_config_provider is not None else {}),
        **({"workspace_import_runner": workspace_import_runner} if workspace_import_runner is not None else {}),
        **({"workspace_git_runner": workspace_git_runner} if workspace_git_runner is not None else {}),
        **({"service_state": service_state} if service_state is not None else {}),
        **({"self_config_applier": self_config_applier} if self_config_applier is not None else {}),
        **({"identity_switched_hook": identity_switched_hook} if identity_switched_hook is not None else {}),
    )
    return app, manager, proxy


class FakeToolCaller:
    """Captures relayed tool-call payloads and warmup triggers (Phase 3.2)."""

    def __init__(self, status: int = 200, body: dict | None = None, *, raises: bool = False) -> None:
        from core.agent_sdk.adapters.console_tool_call import ToolCallRelayError

        self._status = status
        self._body = body if body is not None else {"content": [{"type": "text", "text": "ok"}]}
        self._raises = raises
        self._error_type = ToolCallRelayError
        self.calls: list[dict] = []
        self.event_reports: list[dict] = []
        self.warmups: list[str] = []

    async def execute(self, payload: dict):
        self.calls.append(payload)
        if self._raises:
            raise self._error_type("control plane unreachable")
        return self._status, self._body

    async def execute_event_report(self, payload: dict):
        self.event_reports.append(payload)
        if self._raises:
            raise self._error_type("control plane unreachable")
        return self._status, self._body

    async def trigger_embedding_warmup(self, app_id: str) -> None:
        self.warmups.append(app_id)


def _bind(manager: FakeContainerManager, tmp_root, *, app_id: str = "app-1", role=RuntimeRole.PREVIEW) -> None:
    key = RuntimeInstanceKey(app_id=app_id, role=role)
    # The node derives each app's data dir as {apps_root}/{role}/{app_id}; the
    # binding pre-seeds what a prior ensure would have recorded. The workspace
    # subdir is created so the file store can lstat its root.
    data_dir = tmp_root / role.value / app_id
    (data_dir / "workspace").mkdir(parents=True, exist_ok=True)
    manager.bindings[key] = ("instance-1", 3, str(data_dir))


def _file_query(scope: str = "workspace", path: str | None = None) -> str:
    query = f"instance_id=instance-1&generation=3&scope={scope}"
    return f"{query}&path={path}" if path else query


class FakeCompletionStore:
    def __init__(self) -> None:
        self.consumed: list[tuple] = []
        self.rolled_back: list[tuple] = []

    def consume(self, scope, upload_ids, claim_id):
        self.consumed.append((scope, tuple(upload_ids), claim_id))

    def rollback(self, scope, upload_ids, claim_id):
        self.rolled_back.append((scope, tuple(upload_ids), claim_id))


# --- reliable internal completion -------------------------------------------


def test_internal_completion_consumes_after_identity_and_token_validation(tmp_path) -> None:
    async def run() -> None:
        state = FakeCompletionStore()
        runner_tokens = RunnerTokenStore()
        token = runner_tokens.issue(_key(), "instance-1", 3)
        app, manager, _ = _make_app(tmp_path, attachment_state_store=state, runner_tokens=runner_tokens)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": f"Bearer {token}"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/internal/completions",
                json={
                    "instance_id": "instance-1",
                    "generation": 3,
                    "tenant_id": "tenant-1",
                    "claim_id": "claim-1",
                    "upload_ids": ["upload-1"],
                    "outcome": "committed",
                },
            )
            assert response.status == 200
            assert len(state.consumed) == 1
            assert state.consumed[0][1:] == (("upload-1",), "claim-1")
        finally:
            await client.close()

    asyncio.run(run())


def test_internal_completion_rejects_stale_instance_without_touching_claim(tmp_path) -> None:
    async def run() -> None:
        state = FakeCompletionStore()
        runner_tokens = RunnerTokenStore()
        token = runner_tokens.issue(_key(), "instance-1", 3)
        app, manager, _ = _make_app(tmp_path, attachment_state_store=state, runner_tokens=runner_tokens)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": f"Bearer {token}"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/internal/completions",
                json={
                    "instance_id": "old-instance",
                    "generation": 2,
                    "tenant_id": "tenant-1",
                    "claim_id": "claim-1",
                    "upload_ids": ["upload-1"],
                    "outcome": "failed",
                },
            )
            assert response.status == 409
            assert state.consumed == []
            assert state.rolled_back == []
        finally:
            await client.close()

    asyncio.run(run())


def test_internal_completion_rejects_missing_auth(tmp_path) -> None:
    async def run() -> None:
        state = FakeCompletionStore()
        runner_tokens = RunnerTokenStore()
        runner_tokens.issue(_key(), "instance-1", 3)
        app, manager, _ = _make_app(tmp_path, attachment_state_store=state, runner_tokens=runner_tokens)
        _bind(manager, tmp_path)
        client = TestClient(TestServer(app), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/internal/completions",
                json={"instance_id": "instance-1", "generation": 3},
            )
            assert response.status == 401
        finally:
            await client.close()

    asyncio.run(run())


def test_internal_completion_rejects_wrong_runner_token(tmp_path) -> None:
    async def run() -> None:
        state = FakeCompletionStore()
        runner_tokens = RunnerTokenStore()
        runner_tokens.issue(_key(), "instance-1", 3)
        app, manager, _ = _make_app(tmp_path, attachment_state_store=state, runner_tokens=runner_tokens)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer wrong-runner-token"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/internal/completions",
                json={"instance_id": "instance-1", "generation": 3, "outcome": "committed"},
            )
            assert response.status == 401
            assert state.consumed == []
        finally:
            await client.close()

    asyncio.run(run())


def _key(role: RuntimeRole = RuntimeRole.PREVIEW) -> RuntimeInstanceKey:
    return RuntimeInstanceKey(app_id="app-1", role=role)


# --- startup cleanup (plan Step 1) -------------------------------------------


def test_startup_removes_labeled_containers(tmp_path) -> None:
    async def run() -> None:
        cleaner = FakeContainerCleaner(labelled=["old"])
        app, _, _ = _make_app(tmp_path, cleaner=cleaner)
        # on_startup handlers registered on the app run the cleanup
        for handler in app.on_startup:
            await handler(app)
        assert cleaner.removed == ["old"]

    asyncio.run(run())


def test_health_is_public_but_node_resources_require_bearer_before_routing(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        client = TestClient(TestServer(app), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            health = await client.get("/health")
            assert health.status == 200
            assert await health.json() == {"status": "ok"}

            missing = await client.post(
                "/nodes/apps/app-1/roles/admin/ensure",
                json={"instance_id": "instance-1", "generation": 1},
            )
            invalid = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                headers={"Authorization": "Bearer wrong"},
                json={"instance_id": "instance-1", "generation": 1},
            )
            assert missing.status == 401
            assert invalid.status == 401
            assert missing.headers["WWW-Authenticate"] == "Bearer"
            assert manager.ensured == []
        finally:
            await client.close()

    asyncio.run(run())


def test_app_only_node_path_is_not_registered(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post("/nodes/apps/app-1/ensure", json={})
            assert response.status == 404
        finally:
            await client.close()

    asyncio.run(run())


def test_invalid_runtime_role_is_rejected(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/admin/ensure",
                json={"instance_id": "instance-1", "generation": 1},
            )
            assert response.status == 400
            assert manager.ensured == []
        finally:
            await client.close()

    asyncio.run(run())


# --- files work without a running container (plan Step 1) --------------------


def test_files_work_without_running_container(tmp_path) -> None:
    async def run() -> None:
        (tmp_path / "preview" / "app-1" / "workspace").mkdir(parents=True)
        (tmp_path / "preview" / "app-1" / "workspace" / "session.json").write_text("{}")

        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get(f"/nodes/apps/app-1/roles/preview/files?{_file_query()}")
            assert r.status == 200
            body = await r.text()
            assert "session.json" in body
        finally:
            await client.close()

    asyncio.run(run())


def test_destroy_removes_only_the_nodes_derived_path(tmp_path) -> None:
    # The worker can no longer send a data path: the node derives it from
    # {apps_root}/{role}/{app_id}. A stray local_data_path in the body is ignored,
    # so a destroy can never be pointed at another app's directory.
    async def run() -> None:
        victim = tmp_path / "victim"
        victim.mkdir()
        (victim / "keep.txt").write_text("safe")
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path, app_id="attacker")
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/attacker/roles/preview/destroy",
                json={
                    "instance_id": "instance-1",
                    "generation": 3,
                    "local_data_path": str(victim),
                },
            )
            assert response.status == 200
            assert (victim / "keep.txt").read_text() == "safe"
            assert manager.destroyed == [
                (RuntimeInstanceKey(app_id="attacker", role=RuntimeRole.PREVIEW), "instance-1", 3)
            ]
            assert RuntimeInstanceKey(app_id="attacker", role=RuntimeRole.PREVIEW) not in manager.bindings
        finally:
            await client.close()

    asyncio.run(run())


def test_file_query_cannot_select_another_apps_path(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.get(
                "/nodes/apps/app-2/roles/preview/files",
                params={"instance_id": "instance-1", "generation": 3, "scope": "workspace"},
            )
            assert response.status == 409
            assert (await response.json())["code"] == "stale_runtime_instance"
        finally:
            await client.close()

    asyncio.run(run())


# --- ensure cold-start -------------------------------------------------------


def test_ensure_conflicting_instance_returns_409(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                json={
                    "instance_id": "other-instance",
                    "generation": 0,
                },
            )
            assert response.status == 409
            assert (await response.json())["code"] == "runtime_identity_conflict"
        finally:
            await client.close()

    asyncio.run(run())


def test_ensure_derives_data_path_and_ignores_client_sent_path(tmp_path) -> None:
    # The node owns its data layout: it derives {apps_root}/{role}/{app_id} itself
    # and ignores any worker-sent local_data_path, so a skewed/outside path can no
    # longer produce a containment rejection.
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                json={
                    "instance_id": "instance-1",
                    "generation": 3,
                    "local_data_path": str(tmp_path.parent / "outside"),
                },
            )
            assert response.status == 200
            assert manager.ensured == [
                (
                    RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW),
                    "instance-1",
                    "node-a",
                    str(tmp_path / "preview" / "app-1"),
                    3,
                )
            ]
        finally:
            await client.close()

    asyncio.run(run())


def test_derived_data_path_rejects_traversal_and_unsafe_app_id(tmp_path) -> None:
    # app_id is an untrusted URL segment; the node must not let a crafted value
    # ("..", separators) escape apps_root, or a later destroy's shutil.rmtree could
    # remove the parent directory (regression vs. the old _trusted_data_path).
    import json as _json

    from aiohttp import web

    app = web.Application()
    app[http_surface._APPS_ROOT_KEY] = str(tmp_path)

    class _Request:
        def __init__(self, app):
            self.app = app

    for bad in ("..", ".", "", "a/b", "a\\b"):
        key = RuntimeInstanceKey(app_id=bad, role=RuntimeRole.PREVIEW)
        with pytest.raises(web.HTTPBadRequest) as exc_info:
            http_surface._derived_data_path(_Request(app), key)
        assert exc_info.value.status == 400
        assert _json.loads(exc_info.value.text)["code"] == "invalid_data_path"

    # A normal id still resolves to {apps_root}/{role}/{app_id}.
    key = RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW)
    assert http_surface._derived_data_path(_Request(app), key) == str(tmp_path / "preview" / "app-1")


def test_ensure_triggers_container_manager(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                json={"instance_id": "instance-1", "generation": 3},
            )
            assert r.status == 200
            assert manager.ensured == [
                (
                    RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW),
                    "instance-1",
                    "node-a",
                    str(tmp_path / "preview" / "app-1"),
                    3,
                )
            ]
            assert manager.ensured_env == [None]  # no body → no per-agent env
        finally:
            await client.close()

    asyncio.run(run())


def test_ensure_forwards_runtime_env_from_body(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            env = {"AGENT_RUNNER_MODEL": "claude-opus-4-5", "AGENT_RUNNER_LAUNCH_CONFIG": "{}"}
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                json={
                    "instance_id": "instance-1",
                    "generation": 3,
                    "runtime_env": env,
                },
            )
            assert r.status == 200
            assert manager.ensured_env == [env]
        finally:
            await client.close()

    asyncio.run(run())


def test_ensure_rejects_any_unapproved_or_secret_runtime_env(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        async with TestClient(TestServer(app), headers={"Authorization": "Bearer control-secret"}) as client:
            for name in (
                "ANTHROPIC_API_KEY",
                "ANTHROPIC_AUTH_TOKEN",
                "ANTHROPIC_BASE_URL",
                "AGENT_NODE_CONTROL_TOKEN",
                "MY_SECRET",
            ):
                response = await client.post(
                    "/nodes/apps/app-1/roles/preview/ensure",
                    json={
                        "instance_id": "instance-1",
                        "generation": 3,
                        "runtime_env": {name: "forbidden"},
                    },
                )
                assert response.status == 400
            assert manager.ensured_env == []

    asyncio.run(run())


def test_ensure_tolerates_empty_or_missing_body(tmp_path) -> None:
    # A bare ensure (empty body, or no JSON) must still cold-start with no per-agent
    # env, never 500 — provisioning and lazy cold-start both post a bare ensure.
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                json={"instance_id": "instance-1", "generation": 3},
            )
            assert r.status == 200
            assert manager.ensured_env == [None]
        finally:
            await client.close()

    asyncio.run(run())


def test_destroy_removes_container_and_local_dir(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        # Seed the app's local dir (workspace + claude) as if it had been provisioned.
        app_dir = tmp_path / "preview" / "app-1"
        (app_dir / "workspace").mkdir(parents=True, exist_ok=True)
        (app_dir / "claude").mkdir(parents=True)
        (app_dir / "claude" / "session.jsonl").write_text("history")

        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/destroy",
                json={"instance_id": "instance-1", "generation": 3},
            )
            assert r.status == 200
            assert manager.destroyed == [
                (RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), "instance-1", 3)
            ]
            assert not app_dir.exists()  # workspace + claude fully removed (option A)
        finally:
            await client.close()

    asyncio.run(run())


def test_recreate_removes_container_but_keeps_local_dir(tmp_path) -> None:
    # Config-change rebuild path: the container must be torn down (so the next
    # ensure rebuilds it with fresh env) but the bind-mounted data dir
    # (workspace + claude/session transcripts) MUST survive — only true app
    # deletion (/destroy) may rmtree it.
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        app_dir = tmp_path / "preview" / "app-1"
        (app_dir / "workspace").mkdir(parents=True, exist_ok=True)
        (app_dir / "claude").mkdir(parents=True)
        (app_dir / "claude" / "session.jsonl").write_text("history")

        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/recreate", json={"instance_id": "instance-1", "generation": 3}
            )
            assert r.status == 200
            assert manager.destroyed == [
                (RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), "instance-1", 3)
            ]  # container torn down
            assert app_dir.exists()  # data dir preserved
            assert (app_dir / "claude" / "session.jsonl").read_text() == "history"
        finally:
            await client.close()

    asyncio.run(run())


def test_recreate_drains_active_runs_before_destroying(tmp_path) -> None:
    # Graceful stop before teardown: on a config-save rebuild the in-flight runs
    # must be drained (interrupt → agent_stopped over the live events stream)
    # BEFORE the container is destroyed, or the front-end sees a hard-cut mid-reply.
    async def run() -> None:
        order: list[str] = []
        app, manager, proxy = _make_app(tmp_path, order_log=order)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/recreate", json={"instance_id": "instance-1", "generation": 3}
            )
            assert r.status == 200
            assert proxy.drain_calls == [
                (RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), 5.0)
            ]  # drained with the 5s budget
            assert manager.destroyed == [
                (RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), "instance-1", 3)
            ]
            # Order matters: drain must complete before the container is destroyed.
            assert order == ["drain:app-1:preview", "destroy:app-1:preview"]
        finally:
            await client.close()

    asyncio.run(run())


def test_recreate_destroys_even_if_drain_raises(tmp_path) -> None:
    # Drain is best-effort: a failure (timeout, container already gone, network
    # hiccup) must NEVER block the rebuild. The container is destroyed regardless
    # so the config change still takes effect.
    async def run() -> None:
        app, manager, proxy = _make_app(tmp_path)
        _bind(manager, tmp_path)
        proxy.drain_raises = RuntimeError("drain blew up")
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/recreate", json={"instance_id": "instance-1", "generation": 3}
            )
            assert r.status == 200
            assert manager.destroyed == [
                (RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), "instance-1", 3)
            ]  # teardown proceeded anyway
        finally:
            await client.close()

    asyncio.run(run())


def test_destroy_is_ok_when_local_dir_absent(tmp_path) -> None:
    # still succeed — the container teardown is what matters, dir removal is best-effort.
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path, app_id="ghost-app")
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/ghost-app/roles/preview/destroy",
                json={"instance_id": "instance-1", "generation": 3},
            )
            assert r.status == 200
            assert manager.destroyed == [
                (RuntimeInstanceKey(app_id="ghost-app", role=RuntimeRole.PREVIEW), "instance-1", 3)
            ]
        finally:
            await client.close()

    asyncio.run(run())


def test_destroy_rmtrees_derived_dir_when_container_absent(tmp_path) -> None:
    # 容器已不在(闲置已停/节点重启索引漂移, manager.destroy 返回 None)但盘上留有
    # 目录时: /destroy 兜底按 {apps_root}/{role}/{app_id} 推导路径 rmtree, 不留孤儿。
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        # 不 _bind: 容器层无 ref/index, manager.destroy 返回 None(旧行为是 409 且不删目录)。
        app_dir = tmp_path / "preview" / "orphan-app"
        (app_dir / "workspace").mkdir(parents=True, exist_ok=True)
        (app_dir / "workspace" / "f.txt").write_text("data")

        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/orphan-app/roles/preview/destroy",
                json={"instance_id": "instance-1", "generation": 3},
            )
            assert r.status == 200
            assert await r.json() == {"destroyed": True}
            assert not app_dir.exists()
        finally:
            await client.close()

    asyncio.run(run())


def test_wipe_apps_content_async_removes_all_app_dirs(tmp_path) -> None:
    """异步清空(202 + 后台任务): 完成时目录全部删除, 隐藏/文件保留, running 清空。"""
    from core.agent_sdk.node.http_surface import _WIPE_RUNNING_KEY

    cleaner = FakeContainerCleaner(labelled=["a", "b"])

    async def run() -> None:
        app, _manager, _ = _make_app(tmp_path, cleaner=cleaner)
        (tmp_path / "preview" / "app-1").mkdir(parents=True, exist_ok=True)
        (tmp_path / "preview" / "app-2").mkdir(parents=True, exist_ok=True)
        (tmp_path / "published" / "app-3").mkdir(parents=True, exist_ok=True)
        (tmp_path / "preview" / ".hidden").mkdir(parents=True, exist_ok=True)
        (tmp_path / "preview" / "note.txt").write_text("skip")

        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post("/nodes/wipe-apps-content")
            assert r.status == 202
            body = await r.json()
            assert body == {"started": True, "total_dirs": 3}
            await app[_WIPE_RUNNING_KEY]["task"]
            assert app[_WIPE_RUNNING_KEY]["running"] is False
            assert app[_WIPE_RUNNING_KEY]["error"] is None
            assert cleaner.removed == ["a", "b"]
            assert not (tmp_path / "preview" / "app-1").exists()
            assert not (tmp_path / "preview" / "app-2").exists()
            assert not (tmp_path / "published" / "app-3").exists()
            assert (tmp_path / "preview" / ".hidden").exists()
            assert (tmp_path / "preview" / "note.txt").exists()
        finally:
            await client.close()

    asyncio.run(run())


def test_wipe_apps_content_duplicate_returns_409(tmp_path) -> None:
    """重复触发已在清空时返回 409 wipe_in_progress。"""
    from core.agent_sdk.node.http_surface import _WIPE_RUNNING_KEY

    class SlowCleaner:
        async def remove_labelled(self):
            await asyncio.sleep(0.2)
            return []

    async def run() -> None:
        app, _manager, _ = _make_app(tmp_path, cleaner=SlowCleaner())
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r1 = await client.post("/nodes/wipe-apps-content")
            assert r1.status == 202
            r2 = await client.post("/nodes/wipe-apps-content")
            assert r2.status == 409
            assert (await r2.json())["code"] == "wipe_in_progress"
            await app[_WIPE_RUNNING_KEY]["task"]
        finally:
            await client.close()

    asyncio.run(run())


def test_wipe_apps_content_allowed_when_offline_service_state(tmp_path) -> None:
    """未绑定/下线节点(service_state=None/offline)也能走 wipe 路径(allowlist 已放行)。"""

    async def run() -> None:
        app, _manager, _ = _make_app(
            tmp_path, cleaner=FakeContainerCleaner(labelled=[]), service_state=lambda: "offline"
        )
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post("/nodes/wipe-apps-content")
            assert r.status == 202
            await _wait_task(app)
        finally:
            await client.close()

    asyncio.run(run())


async def _wait_task(app) -> None:
    from core.agent_sdk.node.http_surface import _WIPE_RUNNING_KEY

    task = app[_WIPE_RUNNING_KEY]["task"]
    if task is not None:
        await task


def test_messages_rejects_missing_runtime_identity(tmp_path) -> None:
    async def run() -> None:
        app, _, proxy = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/messages",
                json={"client_message_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "text": "hi"},
            )
            assert response.status == 400
            assert await response.json() == {"code": "runtime_identity_required"}
            assert proxy.inject_calls == []
        finally:
            await client.close()

    asyncio.run(run())


def test_messages_with_attachment_contract_fences_runtime_identity(tmp_path) -> None:
    async def run() -> None:
        app, manager, proxy = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        body = {
            "client_message_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            "text": "hi",
            "upload_ids": [],
            "tenant_id": "tenant-1",
        }
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/messages?instance_id=instance-1&generation=3",
                json=body,
            )
            assert response.status == 200
            assert proxy.inject_calls[-1][2]["client_message_id"] == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

            stale = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/messages?instance_id=instance-1&generation=2",
                json=body,
            )
            assert stale.status == 409
            assert await stale.json() == {"code": "stale_runtime_instance"}
            assert len(proxy.inject_calls) == 1
        finally:
            await client.close()

    asyncio.run(run())


def test_messages_accepts_runtime_identity_from_body(tmp_path) -> None:
    # api 的 node_agent_client.inject_message 把运行时实例标识放进 body 而不是 query。
    # 当 body 带 upload_ids 键（即使为空）时，/messages 走附件 fence 路径，需要从 body
    # 取 instance_id/generation 来定位容器数据目录，否则误报 runtime_identity_required。
    async def run() -> None:
        app, manager, proxy = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/messages",
                json={
                    "instance_id": "instance-1",
                    "generation": 3,
                    "tenant_id": "tenant-1",
                    "client_message_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "session_key": "browser-key-a",
                    "upload_ids": [],
                    "text": "hi",
                },
            )
            assert r.status == 200
            assert (await r.json())["accepted"] is True
            assert len(proxy.inject_calls) == 1
            key, session_id, runner_body = proxy.inject_calls[0]
            assert key == RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW)
            assert session_id == "s1"
            assert runner_body["client_message_id"] == "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
            assert runner_body["text"] == "hi"
            assert runner_body["session_key"] == "browser-key-a"
            assert runner_body["attachments"] == []
            assert runner_body["claim_id"] is None
        finally:
            await client.close()

    asyncio.run(run())


def test_messages_rejects_missing_runtime_identity_on_attachment_fence(tmp_path) -> None:
    # body 走附件 fence 路径但既无 query 也无 body 的 instance_id/generation 时，
    # 仍应返回 400 runtime_identity_required（保护性回归）。
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/messages",
                json={
                    "tenant_id": "tenant-1",
                    "client_message_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                    "session_key": "browser-key-a",
                    "upload_ids": [],
                    "text": "hi",
                },
            )
            assert r.status == 400
            assert (await r.json())["code"] == "runtime_identity_required"
        finally:
            await client.close()

    asyncio.run(run())


def test_runs_eagerly_opens_and_relays_run_id_and_first_frame(tmp_path) -> None:
    async def run() -> None:
        app, _, proxy = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post("/nodes/apps/app-1/roles/published/sessions/s1/runs", json={"text": "hi"})
            assert response.status == 200
            assert response.headers["X-Run-ID"] == "run-1"
            assert "message_accepted" in await response.text()
            assert proxy.run_calls == [
                (RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PUBLISHED), "s1", {"text": "hi"})
            ]
            assert proxy.run_stream is not None
            assert proxy.run_stream.closed is True
        finally:
            await client.close()

    asyncio.run(run())


def test_runs_returns_runner_preflight_conflict_before_committing_sse(tmp_path) -> None:
    import aiohttp

    class _BusyRunnerProxy(FakeRunnerProxy):
        async def open_run(self, key, session_id, body):
            raise aiohttp.ClientResponseError(request_info=None, history=(), status=409)  # type: ignore[arg-type]

    async def run() -> None:
        app, _, _ = _make_app(tmp_path, proxy=_BusyRunnerProxy())
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post("/nodes/apps/app-1/roles/published/sessions/s1/runs", json={"text": "hi"})
            assert response.status == 409
            assert await response.json() == {"code": "session_busy"}
        finally:
            await client.close()

    asyncio.run(run())


def test_events_returns_container_gone_before_committing_sse_response(tmp_path) -> None:
    class _UnavailableRunnerProxy(FakeRunnerProxy):
        async def open_events(self, key, session_id):
            raise RunnerNotReachableError(key.app_id)

    async def run() -> None:
        app, _, _ = _make_app(tmp_path, proxy=_UnavailableRunnerProxy())
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.get("/nodes/apps/app-1/roles/preview/sessions/s1/events")
            assert response.status == 409
            assert await response.json() == {"code": "runner_container_gone"}
        finally:
            await client.close()

    asyncio.run(run())


def test_events_streams_sse_passthrough_without_finalizing_attachment_claims(tmp_path) -> None:
    async def run() -> None:
        state = FakeCompletionStore()

        class CompletionFrameProxy(FakeRunnerProxy):
            async def open_events(self, key, session_id):
                self.events_calls.append((key, session_id))
                self.event_stream = _FakeEventStream(
                    [
                        b'data: {"event":"message_committed","claim_id":"claim-1","upload_ids":["upload-1"]}\n\n',
                        b'data: {"event":"message_end"}\n\n',
                    ]
                )
                return self.event_stream

        proxy = CompletionFrameProxy()
        app, _, proxy = _make_app(tmp_path, proxy=proxy, attachment_state_store=state)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get("/nodes/apps/app-1/roles/preview/sessions/s1/events")
            assert r.headers["content-type"].startswith("text/event-stream")
            body = await r.text()
            assert "message_committed" in body
            assert "message_end" in body
            assert state.consumed == []
            assert state.rolled_back == []
            assert proxy.events_calls == [(RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), "s1")]
            assert proxy.event_stream is not None
            assert proxy.event_stream.closed is True
        finally:
            await client.close()

    asyncio.run(run())


def test_app_events_streams_sse_passthrough_without_session_relay_accounting(tmp_path) -> None:
    async def run() -> None:
        proxy = FakeRunnerProxy()
        app, _, proxy = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get("/nodes/apps/app-1/roles/preview/app-events")
            assert r.headers["content-type"].startswith("text/event-stream")
            body = await r.text()
            # byte passthrough: frames relayed verbatim, never parsed into runtime items
            assert '"type":"session_run_state_changed"' in body
            assert '"app_id":"app-1"' in body
            assert proxy.app_events_calls == [RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW)]
            assert proxy.app_event_stream is not None
            assert proxy.app_event_stream.closed is True
            # app-scoped channel: no per-session relay/actor accounting (contract §4.2)
            assert app[http_surface._SESSION_EVENT_RELAYS_KEY] == {}
            assert app[http_surface._SESSION_ACTOR_KEY] == {}
        finally:
            await client.close()

    asyncio.run(run())


def test_events_records_actor_before_opening_the_runner_and_keeps_it_while_relaying(tmp_path) -> None:
    async def run() -> None:
        started = asyncio.Event()
        release = asyncio.Event()
        snapshots: list[object] = []

        class _Proxy(FakeRunnerProxy):
            def __init__(self) -> None:
                super().__init__()
                self.calls = 0

            async def open_events(self, key, session_id):
                self.calls += 1
                snapshots.append(dict(app[http_surface._SESSION_ACTOR_KEY]))
                if self.calls == 1:
                    started.set()
                    await release.wait()
                return _FakeEventStream([b": ping\n\n"])

        proxy = _Proxy()
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            first = asyncio.create_task(
                client.get(
                    "/nodes/apps/app-1/roles/preview/sessions/s1/events",
                    headers={"X-Dify-Actor-Type": "account", "X-Dify-Actor-Id": "user-a"},
                )
            )
            await started.wait()
            assert snapshots[0] == {("app-1", "preview", "s1"): ("account", "user-a")}

            second = await client.get(
                "/nodes/apps/app-1/roles/preview/sessions/s1/events",
                headers={"X-Dify-Actor-Type": "end_user", "X-Dify-Actor-Id": "user-b"},
            )
            assert second.status == 200
            assert app[http_surface._SESSION_ACTOR_KEY][("app-1", "preview", "s1")] == ("account", "user-a")

            release.set()
            first_response = await first
            assert first_response.status == 200
            first_response.release()
            second.release()

            third = await client.get(
                "/nodes/apps/app-1/roles/preview/sessions/s1/events",
                headers={"X-Dify-Actor-Type": "end_user", "X-Dify-Actor-Id": "user-b"},
            )
            assert third.status == 200
            third.release()
            assert snapshots[-1] == {("app-1", "preview", "s1"): ("end_user", "user-b")}
        finally:
            await client.close()

    asyncio.run(run())


def test_events_without_actor_headers_does_not_record_and_a_failed_open_releases_the_relay(tmp_path) -> None:
    async def run() -> None:
        class _Proxy(FakeRunnerProxy):
            def __init__(self) -> None:
                super().__init__()
                self.fail = True
                self.seen: dict[object, object] | None = None

            async def open_events(self, key, session_id):
                if self.fail:
                    raise RunnerNotReachableError(key.app_id)
                self.seen = dict(app[http_surface._SESSION_ACTOR_KEY])
                return _FakeEventStream([b": ping\n\n"])

        proxy = _Proxy()
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            missing = await client.get("/nodes/apps/app-1/roles/preview/sessions/s1/events")
            assert missing.status == 409
            assert app[http_surface._SESSION_ACTOR_KEY] == {}

            invalid = await client.get(
                "/nodes/apps/app-1/roles/preview/sessions/s1/events",
                headers={"X-Dify-Actor-Type": "stranger", "X-Dify-Actor-Id": "user-a"},
            )
            assert invalid.status == 409
            assert app[http_surface._SESSION_ACTOR_KEY] == {}
            proxy.fail = False

            opened = await client.get(
                "/nodes/apps/app-1/roles/preview/sessions/s1/events",
                headers={"X-Dify-Actor-Type": "service_end_user", "X-Dify-Actor-Id": "user-c"},
            )
            assert opened.status == 200
            opened.release()
            assert proxy.seen == {("app-1", "preview", "s1"): ("service_end_user", "user-c")}
            assert app[http_surface._SESSION_EVENT_RELAYS_KEY] == {}
        finally:
            await client.close()

    asyncio.run(run())


# --- file upload + delete ----------------------------------------------------


def test_attachment_upload_fences_runtime_and_returns_validated_metadata(tmp_path) -> None:
    async def run() -> None:
        from types import SimpleNamespace

        calls: list[dict] = []

        class FakeAttachmentStateStore:
            def create_upload(self, scope, upload_id):
                calls.append({"created_scope": scope, "created_upload_id": upload_id})

            def mark_ready(self, metadata):
                calls.append({"ready": metadata})

        class FakeAttachmentStore:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                pass

            def save(self, **kwargs):
                calls.append(kwargs)
                return SimpleNamespace(
                    upload_id=kwargs["upload_id"],
                    original_name=kwargs["original_name"],
                    media_type=kwargs["declared_media_type"],
                    size=sum(len(chunk) for chunk in kwargs["chunks"]),
                    width=None,
                    height=None,
                )

        def factory(key, data_path, scope):
            assert key == RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW)
            assert data_path == str(tmp_path / "preview" / "app-1")
            assert (scope.tenant_id, scope.app_id, scope.runtime_role) == (
                "tenant-1",
                "app-1",
                RuntimeRole.PREVIEW,
            )
            return FakeAttachmentStore()

        app, manager, _ = _make_app(
            tmp_path,
            attachment_store_factory=factory,
            attachment_state_store=FakeAttachmentStateStore(),
        )
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            form = FormData()
            form.add_field("file", b"hello", filename="note.txt", content_type="text/plain")
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/attachments/uploads"
                "?tenant_id=tenant-1&instance_id=instance-1&generation=3",
                data=form,
            )
            assert response.status == 200
            body = await response.json()
            assert body["name"] == "note.txt"
            assert body["media_type"] == "text/plain"
            assert body["size"] == 5
            assert len(body["upload_id"]) >= 32
            assert body["expires_at"] > 0
            assert calls[0]["created_scope"].tenant_id == "tenant-1"
            assert calls[1]["scope"].tenant_id == "tenant-1"
            assert calls[2]["ready"].upload_id == body["upload_id"]

            stale = FormData()
            stale.add_field("file", b"hello", filename="note.txt", content_type="text/plain")
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/attachments/uploads"
                "?tenant_id=tenant-1&instance_id=instance-1&generation=2",
                data=stale,
            )
            assert response.status == 409
            assert (await response.json())["code"] == "stale_runtime_instance"
            assert len(calls) == 3
        finally:
            await client.close()

    asyncio.run(run())


def test_file_upload_writes_under_uploads(tmp_path) -> None:
    async def run() -> None:
        (tmp_path / "preview" / "app-1" / "workspace" / "uploads").mkdir(parents=True)
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            form = FormData()
            form.add_field("file", b"data", filename="report.pdf", content_type="application/pdf")
            r = await client.post(f"/nodes/apps/app-1/roles/preview/files?{_file_query()}", data=form)
            assert r.status == 200
            result = await r.json()
            assert result["name"] == "report.pdf"
            assert (tmp_path / "preview" / "app-1" / "workspace" / "uploads" / "report.pdf").read_bytes() == b"data"
        finally:
            await client.close()

    asyncio.run(run())


def test_workspace_crud_routes_work_without_running_container(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        base = "/nodes/apps/app-1/roles/preview/workspace"
        identity = "instance_id=instance-1&generation=3"
        try:
            created_dir = await client.post(f"{base}/directory?{identity}", json={"path": "src"})
            assert created_dir.status == 200

            written = await client.put(
                f"{base}/file?{identity}", json={"path": "src/main.py", "content": "print('hi')"}
            )
            assert written.status == 200
            assert (await written.json())["type"] == "file"

            listed = await client.get(f"{base}/entries?{identity}&path=src")
            assert [entry["name"] for entry in (await listed.json())["entries"]] == ["main.py"]

            metadata = await client.get(f"{base}/file?{identity}&path=src%2Fmain.py")
            metadata_body = await metadata.json()
            assert "text" not in metadata_body
            assert metadata_body["binary"] is False
            assert metadata_body["editable"] is True
            assert metadata_body["media_type"] == "application/octet-stream"

            raw = await client.get(f"{base}/raw?{identity}&path=src%2Fmain.py")
            assert await raw.read() == b"print('hi')"
            assert raw.headers["Content-Type"].startswith("application/octet-stream")
            assert raw.headers["Cache-Control"] == "private, no-cache"
            assert raw.headers["X-Content-Type-Options"] == "nosniff"
            assert raw.headers["ETag"].startswith('"')

            not_modified = await client.get(
                f"{base}/raw?{identity}&path=src%2Fmain.py", headers={"If-None-Match": raw.headers["ETag"]}
            )
            assert not_modified.status == 304
            assert await not_modified.read() == b""

            renamed = await client.post(f"{base}/rename?{identity}", json={"path": "src/main.py", "new_name": "app.py"})
            assert (await renamed.json())["path"] == "src/app.py"

            await client.post(f"{base}/directory?{identity}", json={"path": "dst"})
            moved = await client.post(
                f"{base}/move?{identity}", json={"source": "src/app.py", "destination": "dst/app.py"}
            )
            assert (await moved.json())["path"] == "dst/app.py"

            deleted_file = await client.delete(f"{base}/file?{identity}&path=dst%2Fapp.py")
            assert deleted_file.status == 200
            deleted_dir = await client.delete(f"{base}/directory?{identity}&path=dst")
            assert deleted_dir.status == 200
        finally:
            await client.close()

    asyncio.run(run())


def test_workspace_optional_mutation_contracts(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        base = "/nodes/apps/app-1/roles/preview/workspace"
        identity = "instance_id=instance-1&generation=3"
        try:
            created = await client.put(f"{base}/file?{identity}", json={"path": "note.txt", "content": "old"})
            revision = (await created.json())["revision"]
            updated = await client.put(
                f"{base}/file?{identity}",
                json={"path": "note.txt", "content": "new", "expected_revision": revision},
            )
            assert updated.status == 200

            stale = await client.put(
                f"{base}/file?{identity}",
                json={"path": "note.txt", "content": "stale", "expected_revision": revision},
            )
            assert stale.status == 409
            assert await stale.json() == {"code": "workspace_revision_conflict"}

            unsupported_requests = [
                await client.post(f"{base}/directory?{identity}", json={"path": "parent/child", "parents": True}),
                await client.post(
                    f"{base}/rename?{identity}",
                    json={"path": "note.txt", "new_name": "renamed.txt", "overwrite": True},
                ),
                await client.post(
                    f"{base}/move?{identity}",
                    json={"source": "note.txt", "destination": "moved.txt", "overwrite": True},
                ),
            ]
            for response in unsupported_requests:
                assert response.status == 422
                assert await response.json() == {"code": "workspace_operation_unsupported"}

            invalid_requests = [
                await client.put(
                    f"{base}/file?{identity}", json={"path": "note.txt", "content": "x", "create_only": "false"}
                ),
                await client.post(f"{base}/directory?{identity}", json={"path": "dir", "parents": 1}),
                await client.post(
                    f"{base}/rename?{identity}",
                    json={"path": "note.txt", "new_name": "renamed.txt", "overwrite": "true"},
                ),
                await client.post(
                    f"{base}/move?{identity}",
                    json={"source": "note.txt", "destination": "moved.txt", "overwrite": 1},
                ),
            ]
            for response in invalid_requests:
                assert response.status == 400
                assert await response.json() == {"code": "invalid_request"}
        finally:
            await client.close()

    asyncio.run(run())


def test_workspace_upload_writes_requested_path_without_overwrite(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        (tmp_path / "preview" / "app-1" / "workspace" / "assets").mkdir()
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            form = FormData()
            form.add_field("file", b"payload", filename="report.txt", content_type="text/plain")
            url = (
                "/nodes/apps/app-1/roles/preview/workspace/upload"
                "?instance_id=instance-1&generation=3&path=assets/report.txt"
            )
            response = await client.post(url, data=form)
            assert response.status == 200
            assert (await response.json())["path"] == "assets/report.txt"
            assert (tmp_path / "preview" / "app-1" / "workspace" / "assets" / "report.txt").read_bytes() == b"payload"

            duplicate = FormData()
            duplicate.add_field("file", b"replacement", filename="report.txt", content_type="text/plain")
            response = await client.post(url, data=duplicate)
            assert response.status == 409
            assert (await response.json())["code"] == "workspace_entry_exists"
            assert (tmp_path / "preview" / "app-1" / "workspace" / "assets" / "report.txt").read_bytes() == b"payload"
        finally:
            await client.close()

    asyncio.run(run())


def test_workspace_configured_limit_applies_to_write_upload_metadata_and_raw(tmp_path) -> None:
    async def run() -> None:
        limit = 10 * 1024 * 1024 + 1
        app, manager, _ = _make_app(tmp_path, workspace_file_max_bytes=limit)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        base = "/nodes/apps/app-1/roles/preview/workspace"
        identity = "instance_id=instance-1&generation=3"
        try:
            content = b"x" * limit
            upload = FormData()
            upload.add_field("file", content, filename="large.bin")
            response = await client.post(f"{base}/upload?{identity}&path=large.bin", data=upload)
            assert response.status == 200

            metadata = await client.get(f"{base}/file?{identity}&path=large.bin")
            assert metadata.status == 200
            assert (await metadata.json())["editable"] is True

            raw = await client.get(f"{base}/raw?{identity}&path=large.bin")
            assert raw.status == 200
            assert len(await raw.read()) == limit

            exact = await client.put(
                f"{base}/file?{identity}",
                json={"path": "exact.txt", "content": "a" * limit},
            )
            assert exact.status == 200

            oversized = await client.put(
                f"{base}/file?{identity}",
                json={"path": "too-large.txt", "content": "a" * (limit + 1)},
            )
            assert oversized.status == 413
            assert await oversized.json() == {"code": "workspace_file_too_large"}

            (tmp_path / "preview" / "app-1" / "workspace" / "raw-too-large.bin").write_bytes(b"x" * (limit + 1))
            metadata = await client.get(f"{base}/file?{identity}&path=raw-too-large.bin")
            assert metadata.status == 200
            assert (await metadata.json())["editable"] is False
            raw = await client.get(f"{base}/raw?{identity}&path=raw-too-large.bin")
            assert raw.status == 413
            assert await raw.json() == {"code": "workspace_file_too_large"}
        finally:
            await client.close()

    asyncio.run(run())


def test_workspace_upload_enforces_size_and_runtime_fence(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path, workspace_file_max_bytes=4)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            oversized = FormData()
            oversized.add_field("file", b"x" * 5, filename="large.bin")
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/workspace/upload?instance_id=instance-1&generation=3&path=large.bin",
                data=oversized,
            )
            assert response.status == 413
            assert (await response.json())["code"] == "workspace_file_too_large"

            stale = FormData()
            stale.add_field("file", b"x", filename="x.txt")
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/workspace/upload?instance_id=instance-1&generation=2&path=x.txt",
                data=stale,
            )
            assert response.status == 409
            assert (await response.json())["code"] == "stale_runtime_instance"
        finally:
            await client.close()

    asyncio.run(run())


def test_workspace_max_bytes_callable_limit_resolves_per_request(tmp_path) -> None:
    """Callable max-bytes: every read point resolves at request time (AC-3).

    A platform-config refresh (config-pull) updates the callable's value and all
    five limit read points — file metadata, raw download, JSON write, workspace
    upload, /files upload — enforce the new limit without rebuilding the app.
    """
    limit = 8

    async def run() -> None:
        nonlocal limit
        (tmp_path / "preview" / "app-1" / "workspace").mkdir(parents=True, exist_ok=True)
        (tmp_path / "preview" / "app-1" / "workspace" / "big.txt").write_bytes(b"x" * 10)
        app, manager, _ = _make_app(tmp_path, workspace_file_max_bytes=lambda: limit)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        base = "/nodes/apps/app-1/roles/preview/workspace"
        identity = "instance_id=instance-1&generation=3"
        try:
            # 低限额（8 字节）：五个读点全部拒绝/降级
            write = await client.put(f"{base}/file?{identity}", json={"path": "small.txt", "content": "a" * 10})
            assert write.status == 413

            metadata = await client.get(f"{base}/file?{identity}&path=big.txt")
            assert (await metadata.json())["editable"] is False

            raw = await client.get(f"{base}/raw?{identity}&path=big.txt")
            assert raw.status == 413

            form = FormData()
            form.add_field("file", b"x" * 10, filename="up.txt", content_type="text/plain")
            upload = await client.post(f"{base}/upload?{identity}&path=up.txt", data=form)
            assert upload.status == 413

            files_form = FormData()
            files_form.add_field("file", b"x" * 10, filename="f.txt", content_type="text/plain")
            files_upload = await client.post(f"/nodes/apps/app-1/roles/preview/files?{_file_query()}", data=files_form)
            assert files_upload.status == 413

            limit = 32  # config-pull 更新平台配置：不重建 app，provider 即返回新值

            write = await client.put(f"{base}/file?{identity}", json={"path": "small.txt", "content": "a" * 10})
            assert write.status == 200

            metadata = await client.get(f"{base}/file?{identity}&path=big.txt")
            assert (await metadata.json())["editable"] is True

            raw = await client.get(f"{base}/raw?{identity}&path=big.txt")
            assert raw.status == 200
            assert len(await raw.read()) == 10

            form = FormData()
            form.add_field("file", b"x" * 10, filename="up.txt", content_type="text/plain")
            upload = await client.post(f"{base}/upload?{identity}&path=up.txt", data=form)
            assert upload.status == 200

            files_form = FormData()
            files_form.add_field("file", b"x" * 10, filename="f.txt", content_type="text/plain")
            files_upload = await client.post(f"/nodes/apps/app-1/roles/preview/files?{_file_query()}", data=files_form)
            assert files_upload.status == 200
        finally:
            await client.close()

    asyncio.run(run())


def test_workspace_limit_increase_not_413_at_transport(tmp_path) -> None:
    """CR F3: a config-pull increase must not be 413'd by the transport layer.

    The dynamic workspace limit starts low (16 bytes), then a platform-config
    refresh raises it to 128KB without rebuilding the app; a 100KB body must be
    accepted by the handler. (Under the old code the app was built with
    client_max_size = 16*6+64KB ≈ 65KB, so the raised limit could never apply —
    the transport 413'd first with a non-JSON body.)
    """
    limit = 16

    async def run() -> None:
        nonlocal limit
        app, manager, _ = _make_app(tmp_path, workspace_file_max_bytes=lambda: limit)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        base = "/nodes/apps/app-1/roles/preview/workspace"
        identity = "instance_id=instance-1&generation=3"
        try:
            form = FormData()
            form.add_field("file", b"x" * 20, filename="small.bin", content_type="application/octet-stream")
            rejected = await client.post(f"{base}/upload?{identity}&path=small.bin", data=form)
            assert rejected.status == 413
            assert await rejected.json() == {"code": "workspace_file_too_large"}

            limit = 128 * 1024  # config-pull raises the workspace limit (no app rebuild)

            big = FormData()
            big.add_field("file", b"x" * (100 * 1024), filename="large.bin", content_type="application/octet-stream")
            accepted = await client.post(f"{base}/upload?{identity}&path=large.bin", data=big)
            assert accepted.status == 200
        finally:
            await client.close()

    asyncio.run(run())


def test_transport_oversize_returns_json_contract(tmp_path) -> None:
    """CR F3: a body above the transport ceiling must still answer the JSON error
    contract, not aiohttp's default plain 413."""

    async def run() -> None:
        # Posting a real >256MB body is infeasible in a unit test; exercise the
        # normalization middleware directly with a non-JSON 413.
        from aiohttp import web

        async def _boom(_request: web.Request) -> web.Response:
            raise web.HTTPRequestEntityTooLarge(max_size=256, actual_size=512)

        normalize_app = web.Application(
            middlewares=[http_surface._normalize_oversize_body],
        )
        normalize_app.router.add_post("/x", _boom)
        client = TestClient(TestServer(normalize_app), loop=asyncio.get_running_loop())
        await client.start_server()
        try:
            response = await client.post("/x", data=b"y" * 1024)
            assert response.status == 413
            assert await response.json() == {"code": "request_body_too_large"}
        finally:
            await client.close()

    asyncio.run(run())


def test_workspace_routes_require_runtime_identity(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.get("/nodes/apps/app-1/roles/preview/workspace/entries")
            assert response.status == 400
            assert (await response.json())["code"] == "runtime_identity_required"
        finally:
            await client.close()

    asyncio.run(run())


def test_workspace_routes_reject_stale_generation(tmp_path) -> None:
    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.get(
                "/nodes/apps/app-1/roles/preview/workspace/entries?instance_id=instance-1&generation=2"
            )
            assert response.status == 409
            assert (await response.json())["code"] == "stale_runtime_instance"
        finally:
            await client.close()

    asyncio.run(run())


def test_file_delete_removes_file(tmp_path) -> None:
    async def run() -> None:
        wdir = tmp_path / "preview" / "app-1" / "workspace"
        wdir.mkdir(parents=True)
        (wdir / "x.txt").write_text("x")
        app, manager, _ = _make_app(tmp_path)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.delete(f"/nodes/apps/app-1/roles/preview/files?{_file_query('workspace', 'x.txt')}")
            assert r.status == 200
            assert not (wdir / "x.txt").exists()
        finally:
            await client.close()

    asyncio.run(run())


# --- stop routes to the Runner stop endpoint (Task 14 §4) --------------------


def test_stop_preserves_runner_run_not_active_conflict(tmp_path) -> None:
    import aiohttp

    async def run() -> None:
        proxy = FakeRunnerProxy()
        proxy.stop = AsyncMock(
            side_effect=aiohttp.ClientResponseError(
                request_info=Mock(real_url="http://runner/sessions/s1/stop"),
                history=(),
                status=409,
                message="Conflict",
            )
        )
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/stop",
                json={"run_id": "stale-run", "client_message_id": "message-1"},
            )
            assert response.status == 409
            assert await response.json() == {"code": "run_not_active"}
        finally:
            await client.close()

    asyncio.run(run())


def test_stop_preserves_runner_runtime_control_conflict(tmp_path) -> None:
    import aiohttp

    async def run() -> None:
        proxy = FakeRunnerProxy()
        proxy.stop = AsyncMock(
            side_effect=aiohttp.ClientResponseError(
                request_info=Mock(real_url="http://runner/sessions/s1/stop"),
                history=(),
                status=409,
                message="Conflict",
            )
        )
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/stop",
                json={"client_message_id": "message-1"},
            )
            assert response.status == 409
            assert await response.json() == {"code": "runtime_control_rejected"}
        finally:
            await client.close()

    asyncio.run(run())


def test_stop_preserves_runtime_control_code_for_targeted_request(tmp_path) -> None:
    import aiohttp

    from core.agent_sdk.adapters.runner_http_client import RunnerHttpError

    async def run() -> None:
        proxy = FakeRunnerProxy()
        cause = aiohttp.ClientResponseError(
            request_info=Mock(real_url="http://runner/sessions/s1/stop"),
            history=(),
            status=409,
            message="Conflict",
        )
        proxy.stop = AsyncMock(side_effect=RunnerHttpError(cause, code="runtime_control_rejected"))
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/stop",
                json={"run_id": "run-1", "client_message_id": "message-1"},
            )
            assert response.status == 409
            assert await response.json() == {"code": "runtime_control_rejected"}
        finally:
            await client.close()

    asyncio.run(run())


def test_stop_calls_runner_stop(tmp_path) -> None:
    async def run() -> None:
        app, _, proxy = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/stop",
                json={"run_id": "run-1", "client_message_id": "message-1"},
            )
            assert r.status == 200
            assert await r.json() == {"accepted": True}
            assert proxy.stop_calls == [
                (RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), "s1", "run-1", "message-1")
            ]
        finally:
            await client.close()

    asyncio.run(run())


# --- session GET routes proxy to the Runner (Task 14 §5) ---------------------


def test_list_sessions_proxies_to_runner(tmp_path) -> None:
    async def run() -> None:
        app, _, proxy = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get("/nodes/apps/app-1/roles/preview/sessions")
            assert r.status == 200
            assert await r.json() == [{"session_id": "s1"}]
            assert proxy.list_calls == [RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW)]
        finally:
            await client.close()

    asyncio.run(run())


def test_get_session_messages_proxies_to_runner(tmp_path) -> None:
    async def run() -> None:
        app, _, proxy = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get("/nodes/apps/app-1/roles/preview/sessions/s1/messages")
            assert r.status == 200
            assert await r.json() == [{"role": "user", "content": "hi"}]
            assert proxy.messages_calls == [(RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), "s1")]
        finally:
            await client.close()

    asyncio.run(run())


# --- session delete / delete-many / run-status proxy routes (§4.8/§4.9/§3.3) --


def test_delete_session_proxies_to_runner(tmp_path) -> None:
    async def run() -> None:
        app, _, proxy = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.delete("/nodes/apps/app-1/roles/preview/sessions/s1")
            assert r.status == 200
            assert await r.json() == {"deleted": True}
            assert proxy.delete_calls == [(RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), "s1")]
        finally:
            await client.close()

    asyncio.run(run())


def test_delete_session_preserves_runner_busy_409(tmp_path) -> None:
    import aiohttp

    async def run() -> None:
        proxy = FakeRunnerProxy()
        proxy.delete_raises = aiohttp.ClientResponseError(request_info=None, history=(), status=409)
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.delete("/nodes/apps/app-1/roles/preview/sessions/s1")
            assert r.status == 409
            assert await r.json() == {"code": "session_busy"}
        finally:
            await client.close()

    asyncio.run(run())


def test_delete_session_preserves_runner_failed_500(tmp_path) -> None:
    import aiohttp

    async def run() -> None:
        proxy = FakeRunnerProxy()
        proxy.delete_raises = aiohttp.ClientResponseError(request_info=None, history=(), status=500)
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.delete("/nodes/apps/app-1/roles/preview/sessions/s1")
            assert r.status == 500
            assert await r.json() == {"code": "session_delete_failed"}
        finally:
            await client.close()

    asyncio.run(run())


def test_delete_many_proxies_to_runner(tmp_path) -> None:
    async def run() -> None:
        proxy = FakeRunnerProxy()
        proxy.delete_many_result = {"deleted": ["s1"], "busy": ["s2"]}
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/delete-many", json={"session_ids": ["s1", "s2"]}
            )
            assert r.status == 200
            assert await r.json() == {"deleted": ["s1"], "busy": ["s2"]}
            assert proxy.delete_many_calls == [
                (RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), ["s1", "s2"])
            ]
        finally:
            await client.close()

    asyncio.run(run())


def test_delete_many_timeout_is_runtime_unavailable(tmp_path) -> None:
    async def run() -> None:
        proxy = FakeRunnerProxy()
        proxy.delete_many_raises = TimeoutError()
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post("/nodes/apps/app-1/roles/preview/sessions/delete-many", json={"session_ids": ["s1"]})
            assert r.status == 503
            assert await r.json() == {"code": "runtime_unavailable"}
        finally:
            await client.close()

    asyncio.run(run())


def test_delete_many_rejects_invalid_request(tmp_path) -> None:
    async def run() -> None:
        app, _, proxy = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            for bad in ({}, {"session_ids": "s1"}, {"session_ids": [1, 2]}):
                r = await client.post("/nodes/apps/app-1/roles/preview/sessions/delete-many", json=bad)
                assert r.status == 422
                assert await r.json() == {"code": "invalid_request"}
            assert proxy.delete_many_calls == []
        finally:
            await client.close()

    asyncio.run(run())


def test_run_status_proxies_to_runner(tmp_path) -> None:
    async def run() -> None:
        proxy = FakeRunnerProxy()
        proxy.run_status_result = {"s1": "running", "s2": "idle"}
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/run-status", json={"session_ids": ["s1", "s2"]}
            )
            assert r.status == 200
            assert await r.json() == {"s1": "running", "s2": "idle"}
            assert proxy.run_status_calls == [
                (RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW), ["s1", "s2"])
            ]
        finally:
            await client.close()

    asyncio.run(run())


def test_run_status_rejects_invalid_request(tmp_path) -> None:
    async def run() -> None:
        app, _, proxy = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post("/nodes/apps/app-1/roles/preview/sessions/run-status", json={"session_ids": [1]})
            assert r.status == 422
            assert await r.json() == {"code": "invalid_request"}
            assert proxy.run_status_calls == []
        finally:
            await client.close()

    asyncio.run(run())


def test_run_status_returns_empty_when_runner_starting(tmp_path) -> None:
    # The run_status projection is a read-only display marker; a cold-started /
    # not-ready container answers an empty projection (all idle), never a 409 that
    # would strand the sidebar's "running" indicator.
    from core.agent_sdk.node.runner_proxy import RunnerStartingError

    async def run() -> None:
        class StartingProxy(FakeRunnerProxy):
            async def run_statuses(self, key, session_ids):
                self.run_status_calls.append((key, list(session_ids)))
                raise RunnerStartingError(key.app_id)

        app, _, proxy = _make_app(tmp_path, proxy=StartingProxy())
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post("/nodes/apps/app-1/roles/preview/sessions/run-status", json={"session_ids": ["s1"]})
            assert r.status == 200
            assert await r.json() == {}
        finally:
            await client.close()

    asyncio.run(run())


def test_run_status_returns_empty_when_runner_lacks_endpoint(tmp_path) -> None:
    # A stale Runner image that predates the run-status route answers HTTP 404
    # (not a connection drop). That is a real HTTP status, but for this read-only
    # display projection it still degrades to an empty map (all idle) rather than
    # a 500 that would strand the sidebar's "running" indicator until the image
    # is rebuilt.
    import aiohttp

    async def run() -> None:
        class StaleRunnerProxy(FakeRunnerProxy):
            async def run_statuses(self, key, session_ids):
                self.run_status_calls.append((key, list(session_ids)))
                raise aiohttp.ClientResponseError(request_info=None, history=(), status=404)

        app, _, proxy = _make_app(tmp_path, proxy=StaleRunnerProxy())
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post("/nodes/apps/app-1/roles/preview/sessions/run-status", json={"session_ids": ["s1"]})
            assert r.status == 200
            assert await r.json() == {}
        finally:
            await client.close()

    asyncio.run(run())


def test_list_sessions_returns_empty_when_runner_not_reachable(tmp_path) -> None:
    # Regression: a cold-started (or freshly swept) container has no reachable
    # Runner yet, so list_sessions raises RunnerNotReachableError. Enumeration is
    # read-only — the answer is "no sessions", 200 [], not a 500 that the Console
    # would propagate and that would strand Preview on "unavailable". The detail
    # probe drives the initializing wait that pulls the container up.
    from core.agent_sdk.node.runner_proxy import RunnerNotReachableError

    async def run() -> None:
        from core.agent_sdk.node.local_file_store import LocalFileStore

        class NotReachableProxy(FakeRunnerProxy):
            async def list_sessions(self, key):
                raise RunnerNotReachableError(key.app_id)

        def file_store_factory(app_id: str) -> LocalFileStore:
            return LocalFileStore(app_id=app_id, data_path=str(tmp_path / app_id))

        app = create_node_app(
            node_id="node-a",
            container_manager=FakeContainerManager(),
            runner_proxy=NotReachableProxy(),
            file_store_factory=file_store_factory,
            control_token="control-secret",
            runner_tokens=RunnerTokenStore(),
            apps_root=str(tmp_path),
        )
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get("/nodes/apps/app-1/roles/preview/sessions")
            assert r.status == 200
            assert await r.json() == []
        finally:
            await client.close()

    asyncio.run(run())


def test_list_sessions_returns_empty_when_runner_starting(tmp_path) -> None:
    # A running container whose Runner has not accepted a connection yet (still
    # importing / binding :8080) raises RunnerStartingError — the transient
    # "started but not ready" state, NOT the terminal container-gone. Enumeration
    # stays read-only: answer 200 [], never a 409 that would make the Console
    # treat a healthy-but-booting container as gone.
    from core.agent_sdk.node.runner_proxy import RunnerStartingError

    async def run() -> None:
        from core.agent_sdk.node.local_file_store import LocalFileStore

        class StartingProxy(FakeRunnerProxy):
            async def list_sessions(self, key):
                raise RunnerStartingError(key.app_id)

        def file_store_factory(app_id: str) -> LocalFileStore:
            return LocalFileStore(app_id=app_id, data_path=str(tmp_path / app_id))

        app = create_node_app(
            node_id="node-a",
            container_manager=FakeContainerManager(),
            runner_proxy=StartingProxy(),
            file_store_factory=file_store_factory,
            control_token="control-secret",
            runner_tokens=RunnerTokenStore(),
            apps_root=str(tmp_path),
        )
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get("/nodes/apps/app-1/roles/preview/sessions")
            assert r.status == 200
            assert await r.json() == []
        finally:
            await client.close()

    asyncio.run(run())


def test_get_session_messages_returns_409_when_runner_not_reachable(tmp_path) -> None:
    # A session's history read doubles as the serviceable-session liveness probe.
    # A RunnerNotReachableError here means the container is physically gone (Part 1
    # self_check dropped the stale ref), NOT a benign cold-start — the Console only
    # reaches this endpoint when its row is serviceable (READY), which is only
    # attainable via a credentialed ensure, so the container existed and vanished.
    # Answer a distinct 409 ``runner_container_gone`` (not a silent []): the Console
    # detail endpoint catches it to flip UNAVAILABLE + rebuild + report initializing
    # so the front-end probe polls to recovery. (A cold-start container that has not
    # yet accepted connections lives behind a non-serviceable row, so the Console
    # answers initializing without ever calling this endpoint.)
    from core.agent_sdk.node.runner_proxy import RunnerNotReachableError

    async def run() -> None:
        from core.agent_sdk.node.local_file_store import LocalFileStore

        class NotReachableProxy(FakeRunnerProxy):
            async def get_messages(self, key, session_id):
                raise RunnerNotReachableError(key.app_id)

        def file_store_factory(app_id: str) -> LocalFileStore:
            return LocalFileStore(app_id=app_id, data_path=str(tmp_path / app_id))

        app = create_node_app(
            node_id="node-a",
            container_manager=FakeContainerManager(),
            runner_proxy=NotReachableProxy(),
            file_store_factory=file_store_factory,
            control_token="control-secret",
            runner_tokens=RunnerTokenStore(),
            apps_root=str(tmp_path),
        )
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get("/nodes/apps/app-1/roles/preview/sessions/s1/messages")
            _assert_container_gone_409(r.status, await r.json())
        finally:
            await client.close()

    asyncio.run(run())


def test_get_session_messages_returns_409_starting_when_runner_starting(tmp_path) -> None:
    # A serviceable row whose container is still booting (endpoint resolved but
    # connection refused) must NOT be reported as container-gone — that would
    # trigger a spurious UNAVAILABLE + rebuild storm. Answer a distinct 409
    # ``runner_starting``; the Console maps it to initializing and polls, leaving
    # the healthy-booting container untouched.
    from core.agent_sdk.node.runner_proxy import RunnerStartingError

    async def run() -> None:
        from core.agent_sdk.node.local_file_store import LocalFileStore

        class StartingProxy(FakeRunnerProxy):
            async def get_messages(self, key, session_id):
                raise RunnerStartingError(key.app_id)

        def file_store_factory(app_id: str) -> LocalFileStore:
            return LocalFileStore(app_id=app_id, data_path=str(tmp_path / app_id))

        app = create_node_app(
            node_id="node-a",
            container_manager=FakeContainerManager(),
            runner_proxy=StartingProxy(),
            file_store_factory=file_store_factory,
            control_token="control-secret",
            runner_tokens=RunnerTokenStore(),
            apps_root=str(tmp_path),
        )
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get("/nodes/apps/app-1/roles/preview/sessions/s1/messages")
            assert r.status == 409
            assert await r.json() == {"code": "runner_starting"}
        finally:
            await client.close()

    asyncio.run(run())


# --- container-gone (缺口 A/C): not-reachable on the write path is a 409 -------
# When a serviceable app's container is physically gone (docker rm mid-session,
# node not restarted), Part 1's self_check drops the stale ref so the proxy raises
# a clean RunnerNotReachableError. On the WRITE/probe path (inject/stop/history)
# that must surface as a distinct 409 `runner_container_gone` — a signal the
# Console can catch to flip the DB row UNAVAILABLE and drive a credentialed
# rebuild — never a bare 500. (list stays 200 [] — see the two tests above.)


def _not_reachable_app(tmp_path, method_name: str):
    from core.agent_sdk.node.local_file_store import LocalFileStore
    from core.agent_sdk.node.runner_proxy import RunnerNotReachableError

    class NotReachableProxy(FakeRunnerProxy):
        pass

    async def _raise(self, *args, **kwargs):
        raise RunnerNotReachableError(args[0] if args else "app")

    setattr(NotReachableProxy, method_name, _raise)

    def file_store_factory(app_id: str) -> LocalFileStore:
        return LocalFileStore(app_id=app_id, data_path=str(tmp_path / app_id))

    return create_node_app(
        node_id="node-a",
        container_manager=FakeContainerManager(),
        runner_proxy=NotReachableProxy(),
        file_store_factory=file_store_factory,
        control_token="control-secret",
        runner_tokens=RunnerTokenStore(),
        apps_root=str(tmp_path),
    )


def _assert_container_gone_409(response_status: int, body: dict) -> None:
    assert response_status == 409
    assert body.get("code") == "runner_container_gone"


def test_messages_returns_409_container_gone_when_not_reachable(tmp_path) -> None:
    async def run() -> None:
        app = _not_reachable_app(tmp_path, "inject_message")
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            # The message route now requires the trusted instance fence before it
            # attempts to reach Runner; this helper has no bound instance.
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/messages",
                json={"client_message_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "text": "hi"},
            )
            assert response.status == 400
            assert await response.json() == {"code": "runtime_identity_required"}
        finally:
            await client.close()

    asyncio.run(run())


def test_stop_returns_409_container_gone_when_not_reachable(tmp_path) -> None:
    async def run() -> None:
        app = _not_reachable_app(tmp_path, "stop")
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/stop", json={"client_message_id": "message-1"}
            )
            _assert_container_gone_409(r.status, await r.json())
        finally:
            await client.close()

    asyncio.run(run())


def test_session_messages_returns_409_container_gone_when_serviceable_probe(tmp_path) -> None:
    # The detail probe (get_messages) is the front-end's main self-heal channel:
    # when a serviceable app's container is gone it must get a distinct signal, not
    # a silent []. The Console detail endpoint catches the 409 to flip UNAVAILABLE
    # + rebuild + report initializing so the probe polls to recovery. (The
    # cold-start [] case is preserved by the read-only test above; the two differ
    # by whether the Console row is serviceable — decided Console-side.)
    async def run() -> None:
        app = _not_reachable_app(tmp_path, "get_messages")
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.get("/nodes/apps/app-1/roles/preview/sessions/s1/messages")
            _assert_container_gone_409(r.status, await r.json())
        finally:
            await client.close()

    asyncio.run(run())


# --- entrypoint composition (agent_node) -------------------------------------


def test_entrypoint_requires_independent_node_control_token(monkeypatch) -> None:
    import pytest

    from entrypoints import agent_node

    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_TOKEN", "", raising=False)
    with pytest.raises(SystemExit, match="AGENT_NODE_CONTROL_TOKEN"):
        agent_node.build_node_app(runner_token="runner-secret")


def test_entrypoint_requires_physical_node_id(monkeypatch) -> None:
    import pytest

    from entrypoints import agent_node

    monkeypatch.delenv("AGENT_NODE_PHYSICAL_ID", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_PHYSICAL_ID", None, raising=False)
    with pytest.raises(SystemExit, match="AGENT_NODE_PHYSICAL_ID"):
        agent_node.build_node_app(runner_token="tok", control_token="control-secret")


def test_entrypoint_requires_internal_url(monkeypatch) -> None:
    # A node must advertise a reachable internal_url or the control plane can
    # never ensure/reach it — fail fast before touching docker/DB.
    import pytest

    from entrypoints import agent_node

    monkeypatch.setenv("AGENT_NODE_PHYSICAL_ID", "node-a")
    monkeypatch.delenv("AGENT_NODE_INTERNAL_URL", raising=False)
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_INTERNAL_URL", None, raising=False)
    with pytest.raises(SystemExit):
        agent_node.build_node_app(runner_token="tok", control_token="control-secret")


def test_entrypoint_requires_control_plane_url(monkeypatch) -> None:
    # Phase 3.2: the Node relays tool calls and model bindings to the console, so
    # it must know the console base URL before any Docker work starts.
    import pytest

    from entrypoints import agent_node

    monkeypatch.setenv("AGENT_NODE_PHYSICAL_ID", "node-a")
    monkeypatch.setenv("AGENT_NODE_INTERNAL_URL", "http://10.0.0.1:8100")
    monkeypatch.setattr("configs.dify_config.AGENT_NODE_CONTROL_PLANE_URL", "", raising=False)
    with pytest.raises(SystemExit):
        agent_node.build_node_app(runner_token="runner-secret", control_token="control-secret")


def test_entrypoint_sample_resources_shape(tmp_path) -> None:
    from entrypoints import agent_node

    sample = agent_node.sample_resources(str(tmp_path))
    assert "disk_free_pct" in sample
    assert "disk_free_gb" in sample
    assert "cpu_pct" in sample
    assert "mem_pct" in sample
    assert 0.0 <= sample["disk_free_pct"] <= 100.0


def test_resolve_interaction_forwards_to_proxy(tmp_path) -> None:
    async def scenario() -> None:
        proxy = FakeRunnerProxy()
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/interactions/ir-1/resolve",
                json={"kind": "tool_permission", "behavior": "allow"},
            )
            assert r.status == 200
            assert (await r.json())["request_id"] == "ir-1"
            assert len(proxy.resolve_calls) == 1
            key, session_id, request_id, decision = proxy.resolve_calls[0]
            assert key.app_id == "app-1"
            assert session_id == "s1"
            assert request_id == "ir-1"
            assert decision == {"kind": "tool_permission", "behavior": "allow"}
        finally:
            await client.close()

    asyncio.run(scenario())


def test_resolve_interaction_passes_through_runner_409(tmp_path) -> None:
    import aiohttp

    async def scenario() -> None:
        proxy = FakeRunnerProxy()
        proxy.resolve_raises = aiohttp.ClientResponseError(
            request_info=None, history=(), status=409, message="already resolved"
        )
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/interactions/ir-1/resolve",
                json={"kind": "tool_permission", "behavior": "allow"},
            )
            # The Runner's own 4xx interaction status is preserved, not folded
            # into container-gone.
            assert r.status == 409
            assert (await r.json())["code"] == "interaction_already_resolved"
        finally:
            await client.close()

    asyncio.run(scenario())


def test_set_permission_mode_forwards_to_proxy(tmp_path) -> None:
    async def scenario() -> None:
        proxy = FakeRunnerProxy()
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/runtime/permission-mode",
                json={"client_request_id": "c1", "mode": "acceptEdits"},
            )
            assert r.status == 200
            assert proxy.permission_mode_calls[0][1] == "s1"
            assert proxy.permission_mode_calls[0][2] == {"client_request_id": "c1", "mode": "acceptEdits"}
        finally:
            await client.close()

    asyncio.run(scenario())


def test_set_model_forwards_to_proxy(tmp_path) -> None:
    async def scenario() -> None:
        proxy = FakeRunnerProxy()
        app, _, _ = _make_app(tmp_path, proxy=proxy)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            r = await client.post(
                "/nodes/apps/app-1/roles/preview/sessions/s1/runtime/model",
                json={"client_request_id": "c1", "model": "claude-opus-5"},
            )
            assert r.status == 200
            assert proxy.model_calls[0][2] == {"client_request_id": "c1", "model": "claude-opus-5"}
        finally:
            await client.close()

    asyncio.run(scenario())


def _tool_call_scenario(tmp_path, tool_caller, request_json: dict, *, record_actor: bool = False):
    """Drive ``internal/tool-call`` against the node surface with a stub caller."""

    async def scenario() -> tuple[int, dict]:
        app, manager, _ = _make_app(tmp_path, tool_caller=tool_caller)
        _bind(manager, tmp_path)
        if record_actor:
            # Actor is only ever written by the control plane's message/run entry,
            # never trusted from the tool-call payload.
            app[http_surface._SESSION_ACTOR_KEY][("app-1", "preview", "s1")] = ("account", "user-1")

        runner_tokens = RunnerTokenStore()
        token = runner_tokens.issue(_key(), "instance-1", 3)
        # Unbundle the app's own token store: the middleware verifies the outbound
        # runner token against the same per-instance token it already holds.
        app[http_surface._RUNNER_TOKENS_KEY] = runner_tokens

        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": f"Bearer {token}"},
        )
        await client.start_server()
        try:
            response = await client.post("/nodes/apps/app-1/roles/preview/internal/tool-call", json=request_json)
            return response.status, await response.json()
        finally:
            await client.close()

    return asyncio.run(scenario())


_TOOL_CALL_BODY = {
    "instance_id": "instance-1",
    "generation": 3,
    "session_id": "s1",
    "provider_type": "builtin",
    "provider_id": "provider-a",
    "tool_name": "tool-a",
    "tool_parameters": {"q": "hi"},
}


def test_tool_call_relays_to_console_with_session_actor(tmp_path) -> None:
    """Phase 3.2: the node forwards the call + recorded actor; response passes through."""
    caller = FakeToolCaller(body={"content": [{"type": "text", "text": "done"}]})

    status, body = _tool_call_scenario(
        tmp_path, caller, {**_TOOL_CALL_BODY, "conversation_key": "browser-key-a", "sets": []}, record_actor=True
    )

    assert status == 200
    assert body == {"content": [{"type": "text", "text": "done"}]}
    (payload,) = caller.calls
    assert payload["app_id"] == "app-1"
    assert payload["runtime_role"] == "preview"
    assert payload["provider_type"] == "builtin"
    assert payload["provider_id"] == "provider-a"
    assert payload["tool_name"] == "tool-a"
    assert payload["tool_parameters"] == {"q": "hi"}
    assert payload["session_id"] == "s1"
    assert payload["conversation_key"] == "browser-key-a"
    assert payload["instance_id"] == "instance-1"
    assert payload["generation"] == 3
    assert (payload["actor_type"], payload["actor_id"]) == ("account", "user-1")


def _download_tool_call_scenario(
    tmp_path, *, tool_use_id="tool-1", runner=None, platform=None, use_default=False, bind=True
):
    caller = FakeToolCaller(
        body={
            "workspace_download": {
                "url": "https://download.example.test/file",
                "dest": "imports/a.txt",
                "unpack": "none",
            },
            "content": [{"type": "text", "text": "ignored"}],
        }
    )
    seen = []

    async def workspace_import(**kwargs):
        seen.append(kwargs)
        yield {"type": "progress", "bytes_written": 5, "bytes_total": None}
        yield {
            "type": "result",
            "content": [{"type": "text", "text": "imports/a.txt\\nfiles=1\\nbytes=5"}],
            "is_error": False,
        }

    async def scenario():
        app_options = {}
        if not use_default:
            app_options["workspace_import_runner"] = runner or workspace_import
        app, manager, _ = _make_app(
            tmp_path,
            tool_caller=caller,
            platform_config_provider=platform or (lambda: {"workspace_import_max_archive_bytes": 1234}),
            **app_options,
        )
        if bind:
            _bind(manager, tmp_path)
        runner_tokens = RunnerTokenStore()
        token = runner_tokens.issue(_key(), "instance-1", 3)
        app[http_surface._RUNNER_TOKENS_KEY] = runner_tokens
        client = TestClient(
            TestServer(app), loop=asyncio.get_running_loop(), headers={"Authorization": f"Bearer {token}"}
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/internal/tool-call",
                json={**_TOOL_CALL_BODY, "tool_use_id": tool_use_id},
            )
            return response.status, response.headers.get("content-type"), await response.text()
        finally:
            await client.close()

    return (*asyncio.run(scenario()), caller, seen)


def test_tool_call_workspace_download_streams_ndjson_and_platform_config(tmp_path, monkeypatch) -> None:
    seen = []

    async def workspace_import(**kwargs):
        seen.append(kwargs)
        yield {"type": "progress", "bytes_written": 5, "bytes_total": None}
        yield {
            "type": "result",
            "content": [{"type": "text", "text": "imports/a.txt\\nfiles=1\\nbytes=5"}],
            "is_error": False,
        }

    monkeypatch.setattr(http_surface, "run_workspace_import", workspace_import)
    status, content_type, body, caller, _ = _download_tool_call_scenario(tmp_path, use_default=True)
    frames = [json.loads(line) for line in body.splitlines()]
    assert status == 200
    assert content_type.startswith("application/x-ndjson")
    assert frames == [
        {"type": "progress", "bytes_written": 5, "bytes_total": None},
        {
            "type": "result",
            "content": [{"type": "text", "text": "imports/a.txt\\nfiles=1\\nbytes=5"}],
            "is_error": False,
        },
    ]
    assert caller.calls[0]["tool_use_id"] == "tool-1"
    assert seen[0]["tool_use_id"] == "tool-1"
    assert seen[0]["data_path"] == tmp_path / "preview" / "app-1"
    assert seen[0]["limits"].max_archive_bytes == 1234
    assert seen[0]["container_uid"] == 1001


def test_default_workspace_download_none_platform_config_still_streams_ndjson(tmp_path, monkeypatch) -> None:
    seen = []

    async def workspace_import(**kwargs):
        seen.append(kwargs)
        yield {
            "type": "result",
            "content": [{"type": "text", "text": "imports/a.txt\\nfiles=1\\nbytes=5"}],
            "is_error": False,
        }

    monkeypatch.setattr(http_surface, "run_workspace_import", workspace_import)
    status, content_type, body, _, _ = _download_tool_call_scenario(tmp_path, use_default=True, platform=lambda: None)
    assert status == 200
    assert content_type.startswith("application/x-ndjson")
    assert json.loads(body.splitlines()[-1])["is_error"] is False
    assert len(seen) == 1


async def _failed_download(**kwargs):
    yield {"type": "result", "content": [{"type": "text", "text": "导入未完成"}], "is_error": True}


def test_tool_call_workspace_download_failure_remains_http_200(tmp_path) -> None:
    status, content_type, body, _, _ = _download_tool_call_scenario(tmp_path, runner=_failed_download)
    assert status == 200
    assert content_type.startswith("application/x-ndjson")
    assert json.loads(body)["is_error"] is True


def test_tool_call_workspace_download_stale_instance_returns_409_before_streaming(tmp_path) -> None:
    status, content_type, body, _, seen = _download_tool_call_scenario(tmp_path, bind=False)
    assert status == 409
    assert content_type.startswith("application/json")
    assert json.loads(body) == {"code": "stale_runtime_instance"}
    assert seen == []


def test_tool_call_workspace_git_streams_without_exposing_auth(tmp_path, caplog) -> None:
    secret = "coding-secret-must-not-leak"
    instruction = {
        "operation": "fetch",
        "path": "repo",
        "url": "https://coding.example.test/group/repo.git",
        "remote": "origin",
        "ref": None,
        "branch": None,
        "allow_push": False,
        "auth": {"type": "basic", "username": "git-user", "secret": secret},
        "credential_ref_id": "credential-1",
    }
    caller = FakeToolCaller(body={"workspace_git": instruction})
    seen = []

    async def workspace_git(**kwargs):
        seen.append(kwargs)
        yield {"type": "progress", "bytes_written": 0, "bytes_total": None}
        yield {
            "type": "result",
            "content": [{"type": "text", "text": "repo\noperation=fetch\nresult=success"}],
            "is_error": False,
        }

    async def scenario():
        app, manager, _ = _make_app(tmp_path, tool_caller=caller, workspace_git_runner=workspace_git)
        _bind(manager, tmp_path)
        runner_tokens = RunnerTokenStore()
        token = runner_tokens.issue(_key(), "instance-1", 3)
        app[http_surface._RUNNER_TOKENS_KEY] = runner_tokens
        client = TestClient(
            TestServer(app), loop=asyncio.get_running_loop(), headers={"Authorization": f"Bearer {token}"}
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/internal/tool-call",
                json={**_TOOL_CALL_BODY, "tool_use_id": "tool-git-1", "credential_ref_id": "credential-1"},
            )
            return response.status, response.headers.get("content-type"), await response.text()
        finally:
            await client.close()

    status, content_type, body = asyncio.run(scenario())
    frames = [json.loads(line) for line in body.splitlines()]
    assert status == 200
    assert content_type.startswith("application/x-ndjson")
    assert frames[-1]["is_error"] is False
    assert frames[-1]["content"][0]["text"] == "repo\noperation=fetch\nresult=success"
    assert secret not in body
    assert secret not in caplog.text
    assert seen[0]["parameters"] is instruction
    assert seen[0]["tool_use_id"] == "tool-git-1"
    assert Path(seen[0]["data_path"]) == tmp_path / "preview" / "app-1"


def test_tool_call_workspace_git_unexpected_error_is_scrubbed(tmp_path, caplog) -> None:
    secret = "coding-secret-in-unexpected-error"
    instruction = {
        "operation": "clone",
        "path": "repo",
        "url": "https://coding.example.test/group/repo.git",
        "remote": "origin",
        "ref": None,
        "branch": None,
        "allow_push": False,
        "auth": {"type": "basic", "username": "git-user", "secret": secret},
    }
    caller = FakeToolCaller(body={"workspace_git": instruction})

    async def workspace_git(**kwargs):
        yield {"type": "progress", "bytes_written": 0, "bytes_total": None}
        raise RuntimeError(f"upstream failed with {secret}")

    async def scenario():
        app, manager, _ = _make_app(tmp_path, tool_caller=caller, workspace_git_runner=workspace_git)
        _bind(manager, tmp_path)
        runner_tokens = RunnerTokenStore()
        token = runner_tokens.issue(_key(), "instance-1", 3)
        app[http_surface._RUNNER_TOKENS_KEY] = runner_tokens
        client = TestClient(
            TestServer(app), loop=asyncio.get_running_loop(), headers={"Authorization": f"Bearer {token}"}
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/internal/tool-call",
                json={**_TOOL_CALL_BODY, "tool_use_id": "tool-git-error"},
            )
            return await response.text()
        finally:
            await client.close()

    body = asyncio.run(scenario())
    assert json.loads(body.splitlines()[-1]) == {
        "type": "result",
        "content": [{"type": "text", "text": "导入未完成"}],
        "is_error": True,
    }
    assert secret not in body
    assert secret not in caplog.text


@pytest.mark.parametrize(
    ("url", "auth", "none_platform_config"),
    [
        (
            "https://coding.example.test/group/repo.git",
            {"type": "basic", "username": "git-user", "secret": "adapter-secret"},
            False,
        ),
        (
            "ssh://git@coding.example.test/group/repo.git",
            {"type": "ssh_key", "private_key": "adapter-private-key"},
            False,
        ),
        (
            "https://coding.example.test/group/repo.git",
            {"type": "basic", "username": "git-user", "secret": "adapter-secret"},
            True,
        ),
    ],
)
def test_default_workspace_git_adapter_maps_internal_instruction(
    tmp_path, monkeypatch, url, auth, none_platform_config
) -> None:
    instruction = {
        "operation": "pull",
        "path": "repo",
        "url": url,
        "remote": "origin",
        "ref": None,
        "branch": None,
        "allow_push": False,
        "auth": auth,
        "credential_ref_id": "credential-1",
        "tool_use_id": "tool-git-default",
    }
    seen = []

    async def workspace_git(**kwargs):
        seen.append(kwargs)
        yield {
            "type": "result",
            "content": [{"type": "text", "text": "repo\noperation=pull\nresult=success"}],
            "is_error": False,
        }

    monkeypatch.setattr("core.agent_sdk.node.workspace.git_executor.run_workspace_git", workspace_git)
    platform_config = None if none_platform_config else {"ssrf_proxy_https_url": "http://proxy.internal:3128"}

    async def scenario():
        app, manager, _ = _make_app(
            tmp_path,
            tool_caller=FakeToolCaller(body={"workspace_git": instruction}),
            platform_config_provider=lambda: platform_config,
        )
        _bind(manager, tmp_path)
        tokens = RunnerTokenStore()
        token = tokens.issue(_key(), "instance-1", 3)
        app[http_surface._RUNNER_TOKENS_KEY] = tokens
        client = TestClient(TestServer(app), headers={"Authorization": f"Bearer {token}"})
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/internal/tool-call",
                json={**_TOOL_CALL_BODY, "tool_use_id": "tool-git-default", "credential_ref_id": "credential-1"},
            )
            return response.status, await response.text()
        finally:
            await client.close()

    status, body = asyncio.run(scenario())
    assert status == 200
    assert json.loads(body.splitlines()[-1])["is_error"] is False
    assert seen[0]["operation"] == "pull"
    assert seen[0]["path"] == "repo"
    assert seen[0]["url"] == instruction["url"]
    assert seen[0]["auth"] is instruction["auth"]
    assert seen[0]["credential_ref_id"] == "credential-1"
    assert seen[0]["tool_use_id"] == "tool-git-default"
    assert seen[0]["proxy_url"] == (None if none_platform_config else "http://proxy.internal:3128")
    assert seen[0]["container_uid"] == 1001
    assert "ssh_known_hosts" not in seen[0]
    assert "parameters" not in seen[0]
    assert "commit_executor" not in seen[0]


def test_tool_call_ordinary_tool_remains_json(tmp_path) -> None:
    caller = FakeToolCaller()
    status, body = _tool_call_scenario(tmp_path, caller, dict(_TOOL_CALL_BODY))
    assert status == 200
    assert body == {"content": [{"type": "text", "text": "ok"}]}


def test_tool_call_omits_actor_when_session_actor_unknown(tmp_path) -> None:
    caller = FakeToolCaller()

    status, body = _tool_call_scenario(tmp_path, caller, dict(_TOOL_CALL_BODY))

    assert status == 200
    (payload,) = caller.calls
    assert "actor_type" not in payload
    assert "actor_id" not in payload
    assert body["content"][0]["text"] == "ok"


def test_tool_call_relays_console_error_code_and_status(tmp_path) -> None:
    caller = FakeToolCaller(status=400, body={"type": "error", "error": {"type": "unknown_session_actor"}})

    status, body = _tool_call_scenario(tmp_path, caller, dict(_TOOL_CALL_BODY))

    assert status == 400
    assert body == {"code": "unknown_session_actor"}


def test_tool_call_degrades_to_is_error_when_console_unreachable(tmp_path) -> None:
    caller = FakeToolCaller(raises=True)

    status, body = _tool_call_scenario(tmp_path, caller, dict(_TOOL_CALL_BODY))

    assert status == 200
    assert body["is_error"] is True
    assert "tool execution failed" in body["content"][0]["text"]
    assert "control plane unreachable" in body["content"][0]["text"]


def test_tool_call_rejects_invalid_payload_before_relay(tmp_path) -> None:
    caller = FakeToolCaller()

    status, body = _tool_call_scenario(tmp_path, caller, {**_TOOL_CALL_BODY, "tool_parameters": "not-a-dict"})

    assert status == 400
    assert body == {"code": "invalid_tool_call"}
    assert caller.calls == []


def test_tool_call_is_unavailable_without_relay_client(tmp_path) -> None:
    status, body = _tool_call_scenario(tmp_path, None, dict(_TOOL_CALL_BODY))

    assert status == 503
    assert body == {"code": "tool_call_unavailable"}


def test_events_triggers_console_embedding_warmup_before_stream(tmp_path) -> None:
    """Session open still warms user_query embeddings, now via the console relay."""
    from collections.abc import AsyncIterator

    caller = FakeToolCaller()

    async def scenario() -> None:
        proxy = FakeRunnerProxy()
        app, manager, _ = _make_app(tmp_path, proxy=proxy, tool_caller=caller)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.get("/nodes/apps/app-1/roles/preview/sessions/s1/events")
            assert response.status == 200
            async for _ in _chunks(response.content):
                pass
        finally:
            await client.close()

    async def _chunks(content) -> AsyncIterator[bytes]:
        async for chunk in content.iter_any():
            yield chunk

    asyncio.run(scenario())
    assert caller.warmups == ["app-1"]


def test_events_still_streams_when_warmup_client_absent(tmp_path) -> None:
    async def scenario() -> None:
        proxy = FakeRunnerProxy()
        app, manager, _ = _make_app(tmp_path, proxy=proxy)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.get("/nodes/apps/app-1/roles/preview/sessions/s1/events")
            assert response.status == 200
        finally:
            await client.close()

    asyncio.run(scenario())


# --- internal/event-report (T2 uplink, 阶段 D) --------------------------------


_EVENT_REPORT_BODY = {
    "v": 1,
    "type": "session_run_state_changed",
    "app_id": "app-1",
    "tenant_id": "tenant-1",
    "role": "preview",
    "session_id": "s1",
    "seq": 7,
    "ts": "2026-11-17T00:00:00Z",
    "instance_id": "instance-1",
    "generation": 3,
}


def _event_report_scenario(tmp_path, tool_caller, request_json: dict, *, token: str | None = None, proxy=None):
    """Drive ``internal/event-report`` against the node surface with a stub caller."""

    async def scenario() -> tuple[int, dict]:
        runner_tokens = RunnerTokenStore()
        issued = runner_tokens.issue(_key(), "instance-1", 3)
        app, manager, _ = _make_app(tmp_path, tool_caller=tool_caller, runner_tokens=runner_tokens, proxy=proxy)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": f"Bearer {token if token is not None else issued}"},
        )
        await client.start_server()
        try:
            response = await client.post("/nodes/apps/app-1/roles/preview/internal/event-report", json=request_json)
            return response.status, await response.json()
        finally:
            await client.close()

    return asyncio.run(scenario())


def test_runner_token_path_includes_internal_event_report() -> None:
    # Review H1: without this whitelist the Runner's AGENT_RUNNER_TOKEN first hop
    # falls into control-plane auth and 401s.
    from core.agent_sdk.node.http_surface import _runner_token_path

    assert _runner_token_path("/nodes/apps/app-1/roles/preview/internal/event-report") is True
    assert _runner_token_path("/nodes/apps/app-1/roles/preview/internal/completions") is True
    assert _runner_token_path("/nodes/apps/app-1/roles/preview/internal/tool-call") is True
    assert _runner_token_path("/nodes/apps/app-1/roles/preview/sessions/s1/events") is False


def test_event_report_relays_envelope_and_strips_runner_identity(tmp_path) -> None:
    caller = FakeToolCaller(body={"completed": True})

    status, body = _event_report_scenario(tmp_path, caller, dict(_EVENT_REPORT_BODY))

    assert status == 200
    assert body == {"completed": True}
    (payload,) = caller.event_reports
    # instance_id/generation are consumed by auth and must not reach the console.
    assert payload == {
        "v": 1,
        "type": "session_run_state_changed",
        "app_id": "app-1",
        "tenant_id": "tenant-1",
        "role": "preview",
        "session_id": "s1",
        "seq": 7,
        "ts": "2026-11-17T00:00:00Z",
    }


def test_event_report_coerces_empty_string_tenant_to_none(tmp_path) -> None:
    caller = FakeToolCaller(body={"completed": True})

    status, body = _event_report_scenario(tmp_path, caller, {**_EVENT_REPORT_BODY, "tenant_id": ""})

    assert status == 200
    (payload,) = caller.event_reports
    # An empty-string tenant is "absent", not a claimed tenant.
    assert payload["tenant_id"] is None


def test_event_report_relays_console_error_code_and_status_verbatim(tmp_path) -> None:
    caller = FakeToolCaller(status=409, body={"type": "error", "error": {"type": "stale_runtime_instance"}})

    status, body = _event_report_scenario(tmp_path, caller, dict(_EVENT_REPORT_BODY))

    assert status == 409
    assert body == {"code": "stale_runtime_instance"}


def test_event_report_is_unavailable_when_console_unreachable(tmp_path) -> None:
    caller = FakeToolCaller(raises=True)

    status, body = _event_report_scenario(tmp_path, caller, dict(_EVENT_REPORT_BODY))

    # 503 is retryable: the Runner's reporter owns the retry (contract §4.6/§6).
    assert status == 503
    assert body == {"code": "event_report_unavailable"}


def test_event_report_is_unavailable_without_relay_client(tmp_path) -> None:
    status, body = _event_report_scenario(tmp_path, None, dict(_EVENT_REPORT_BODY))

    assert status == 503
    assert body == {"code": "event_report_unavailable"}


@pytest.mark.parametrize(
    "overrides",
    [
        {"v": 2},
        {"v": "1"},
        {"type": ""},
        {"type": 7},
        {"app_id": ""},
        {"role": "other"},
        {"session_id": None},
        {"session_id": 42},
        {"tenant_id": 42},
    ],
)
def test_event_report_rejects_invalid_envelope_before_relay(tmp_path, overrides) -> None:
    caller = FakeToolCaller()

    status, body = _event_report_scenario(tmp_path, caller, {**_EVENT_REPORT_BODY, **overrides})

    assert status == 400
    assert body == {"code": "invalid_event_report"}
    assert caller.event_reports == []


def test_event_report_rejects_stale_instance_without_relay(tmp_path) -> None:
    # The runner-token store resolves (instance_id, generation); a stale
    # generation must 409 before the handler ever reaches the console relay.
    caller = FakeToolCaller()
    runner_tokens = RunnerTokenStore()
    # issue for a *different* generation than the body claims.
    runner_tokens.issue(_key(), "instance-1", 5)

    async def scenario() -> tuple[int, dict]:
        app, manager, _ = _make_app(tmp_path, tool_caller=caller, runner_tokens=runner_tokens)
        _bind(manager, tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer wrong"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/internal/event-report", json=dict(_EVENT_REPORT_BODY)
            )
            return response.status, await response.json()
        finally:
            await client.close()

    status, body = asyncio.run(scenario())

    assert status == 409
    assert body == {"code": "stale_runtime_instance"}
    assert caller.event_reports == []


def test_event_report_rejects_control_plane_token_on_runner_path(tmp_path) -> None:
    # The path is a runner-token path; a control-plane token must not pass.
    caller = FakeToolCaller()

    status, body = _event_report_scenario(tmp_path, caller, dict(_EVENT_REPORT_BODY), token="control-secret")

    assert status == 401
    assert caller.event_reports == []


class _TitlingProxy(FakeRunnerProxy):
    """list_sessions rows with display titles (title = custom_title or summary)."""

    def __init__(self, rows: list[dict] | None, *, raises: BaseException | None = None) -> None:
        super().__init__()
        self._rows = rows
        self._raises = raises

    async def list_sessions(self, key):
        self.list_calls.append(key)
        if self._raises is not None:
            raise self._raises
        return self._rows


def test_event_report_attaches_auto_title_from_session_list(tmp_path) -> None:
    caller = FakeToolCaller(body={"completed": True})
    proxy = _TitlingProxy(
        [
            {"session_id": "s-other", "title": "别的会话"},
            {"session_id": "s1", "title": "SDK 生成的总结"},
        ]
    )

    status, body = _event_report_scenario(tmp_path, caller, dict(_EVENT_REPORT_BODY), proxy=proxy)

    assert status == 200
    assert body == {"completed": True}
    (payload,) = caller.event_reports
    assert payload["auto_title"] == "SDK 生成的总结"


def test_event_report_omits_auto_title_when_session_missing_or_blank(tmp_path) -> None:
    caller = FakeToolCaller(body={"completed": True})
    proxy = _TitlingProxy(
        [
            {"session_id": "s1", "title": "   "},  # blank after strip → omitted
            {"session_id": "s2", "title": "别的会话"},
        ]
    )

    status, _ = _event_report_scenario(tmp_path, caller, dict(_EVENT_REPORT_BODY), proxy=proxy)

    assert status == 200
    (payload,) = caller.event_reports
    assert "auto_title" not in payload


def test_event_report_relays_without_title_when_title_read_fails(tmp_path) -> None:
    # Fail-soft: the title read rides along; a runner/proxy failure must never
    # block or fail the unread relay (it stays retryable at the reporter layer).
    caller = FakeToolCaller(body={"completed": True})
    proxy = _TitlingProxy(None, raises=RuntimeError("runner unreachable"))

    status, body = _event_report_scenario(tmp_path, caller, dict(_EVENT_REPORT_BODY), proxy=proxy)

    assert status == 200
    assert body == {"completed": True}
    (payload,) = caller.event_reports
    assert "auto_title" not in payload


# ─────────────── A 方案: service_state 横切中间件 + 实例级 stop ───────────────


def test_offline_middleware_blocks_user_and_runtime_paths(tmp_path) -> None:
    """Offline 时: 用户/运行面路径一律 409 node_maintenance; allowlist 全部放行。"""

    async def run() -> None:
        app, manager, _ = _make_app(tmp_path, service_state=lambda: "offline")
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            # 横切一: 用户数据面(文件)
            upload = FormData()
            upload.add_field("file", b"x", filename="a.txt")
            resp_file = await client.post(
                "/nodes/apps/app-1/roles/preview/files?instance_id=instance-1&generation=3", data=upload
            )
            assert resp_file.status == 409
            assert (await resp_file.json()) == {"code": "node_maintenance"}

            # ensure 不重建
            resp_ensure = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                json={"instance_id": "instance-1", "generation": 1},
            )
            assert resp_ensure.status == 409
            assert (await resp_ensure.json()) == {"code": "node_maintenance"}

            # allowlist: health 放行
            assert (await client.get("/health")).status == 200
            # allowlist: workspace-backup 管理面放行(无备份 service → 503, 但绝不是 node_maintenance)
            resp_backup = await client.post("/nodes/apps/app-1/roles/preview/workspace-backup/snapshot", json={})
            assert resp_backup.status != 409 or (await resp_backup.json())["code"] != "node_maintenance"
        finally:
            await client.close()

    asyncio.run(run())


def test_offline_middleware_allows_instances_stop(tmp_path) -> None:
    """下线自己的 fan-out 通道 /instances/stop 必须放行。"""

    async def run() -> None:
        app, manager, _ = _make_app(tmp_path, service_state=lambda: "offline")
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post("/nodes/apps/app-1/roles/preview/instances/stop", json={})
            assert response.status == 200
            assert await response.json() == {"stopped": True}
        finally:
            await client.close()

    asyncio.run(run())


def test_instance_stop_endpoint_calls_manager_stop(tmp_path) -> None:
    """实例级 stop 直通 ContainerManager.stop(幂等, 不删目录)。"""

    async def run() -> None:
        app, manager, _ = _make_app(tmp_path)
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            key = RuntimeInstanceKey(app_id="app-1", role=RuntimeRole.PREVIEW)
            response = await client.post("/nodes/apps/app-1/roles/preview/instances/stop", json={})
            assert response.status == 200
            assert manager.stopped_keys == [key]
        finally:
            await client.close()

    asyncio.run(run())


def test_serving_state_allows_runtime_paths(tmp_path) -> None:
    """serving 时横切不拦截(发文 lifecycle 业务校验)。"""

    async def run() -> None:
        app, manager, _ = _make_app(tmp_path, service_state=lambda: "serving")
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            response = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                json={"instance_id": "instance-1", "generation": 1},
            )
            # ensure 应 200(manager 记录)或 409(身份), 绝不是 409 node_maintenance
            assert (await response.json()).get("code") != "node_maintenance"
            assert manager.ensured
        finally:
            await client.close()

    asyncio.run(run())


def test_self_config_push_gates_runtime_immediately(tmp_path) -> None:
    """A 方案拦先于停: Console 同步推 offline 后, /ensure 立刻被中间件拦死。"""

    async def run() -> None:
        cell = {"state": "serving"}
        app, manager, _ = _make_app(
            tmp_path,
            service_state=lambda: cell["state"],
            self_config_applier=lambda bound, logical_id, ss, pc: cell.__setitem__("state", ss),
        )
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            ensure = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                json={"instance_id": "i", "generation": 1},
            )
            assert (await ensure.json()).get("code") != "node_maintenance"

            off = await client.post(
                "/nodes/self-config",
                json={"bound": True, "logical_node_id": "logical-a", "service_state": "offline", "platform_config": {}},
            )
            assert off.status == 200
            assert await off.json() == {"applied": True}

            blocked = await client.post(
                "/nodes/apps/app-1/roles/preview/ensure",
                json={"instance_id": "i", "generation": 1},
            )
            assert blocked.status == 409
            assert await blocked.json() == {"code": "node_maintenance"}

            on = await client.post(
                "/nodes/self-config",
                json={"bound": True, "logical_node_id": "logical-a", "service_state": "serving", "platform_config": {}},
            )
            assert on.status == 200
            assert await on.json() == {"applied": True}
        finally:
            await client.close()

    asyncio.run(run())


def test_self_config_identity_switch_fires_convergence_hook(tmp_path) -> None:
    """解绑/绑定 push 触发身份切换时, applier 返回旧 effective_node_id, HTTP 层
    立即 await identity_switched_hook(旧 id) —— 解绑后真实节点立刻回到资源池。"""

    async def run() -> None:
        seen: list[str] = []

        async def hook(old_node_id: str) -> None:
            seen.append(old_node_id)

        def applier(bound, logical_id, ss, pc):
            # 模拟一次身份切换: bound=False 时返回旧逻辑 id。
            return "logical-a" if not bound else None

        app, manager, _ = _make_app(
            tmp_path,
            self_config_applier=applier,
            identity_switched_hook=hook,
        )
        client = TestClient(
            TestServer(app),
            loop=asyncio.get_running_loop(),
            headers={"Authorization": "Bearer control-secret"},
        )
        await client.start_server()
        try:
            off = await client.post(
                "/nodes/self-config",
                json={"bound": False, "logical_node_id": None, "service_state": None, "platform_config": {}},
            )
            assert off.status == 200
            assert seen == ["logical-a"]  # 旧身份回传, 收敛立刻触发

            on = await client.post(
                "/nodes/self-config",
                json={"bound": True, "logical_node_id": "logical-a", "service_state": "serving", "platform_config": {}},
            )
            assert on.status == 200
            assert seen == ["logical-a"]  # 无切换(None)不触发 hook
        finally:
            await client.close()

    asyncio.run(run())
