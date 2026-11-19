"""Control-plane gateway to the role-scoped Node Agent HTTP API."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any, Protocol, cast
from urllib.parse import urlencode

from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey
from core.agent_sdk.permission_modes import SessionPermissionMode


class _EventStream(Protocol):
    run_id: str | None

    def __iter__(self) -> Iterator[bytes]: ...
    def close(self) -> None: ...


class _Transport(Protocol):
    def stream_post(self, url: str, json: dict[str, Any]) -> Iterator[bytes]: ...
    def open_post_stream(self, url: str, json: dict[str, Any]) -> object: ...
    def stream_get(self, url: str) -> Iterator[bytes]: ...
    def open_get_stream(self, url: str, headers: dict[str, str] | None = None) -> object: ...
    def post(self, url: str, json: dict[str, Any]) -> dict[str, Any]: ...
    def get(self, url: str) -> Any: ...
    def get_raw(self, url: str, *, if_none_match: str | None = None) -> Any: ...
    def put(self, url: str, json: dict[str, Any]) -> Any: ...
    def delete(self, url: str) -> Any: ...
    def upload(self, url: str, filename: str, content: bytes, *, media_type: str | None = None) -> dict[str, Any]: ...


ACTOR_TYPE_HEADER = "X-Dify-Actor-Type"
ACTOR_ID_HEADER = "X-Dify-Actor-Id"


class NodeAgentClient:
    def __init__(self, *, transport: _Transport, node_url: str) -> None:
        self._transport = transport
        self._base = node_url.rstrip("/")

    def _url(self, key: RuntimeInstanceKey, suffix: str = "") -> str:
        return f"{self._base}/nodes/apps/{key.app_id}/roles/{key.role.value}{suffix}"

    def inject_message(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        body: dict[str, Any],
        *,
        instance_id: str,
        generation: int,
    ) -> dict[str, Any]:
        query = self._workspace_query(instance_id=instance_id, generation=generation)
        return self._transport.post(self._url(key, f"/sessions/{session_id}/messages?{query}"), body)

    def open_run(self, key: RuntimeInstanceKey, session_id: str, body: dict[str, Any]) -> _EventStream:
        stream = self._transport.open_post_stream(self._url(key, f"/sessions/{session_id}/runs"), body)
        return cast(_EventStream, stream)

    def stream_events(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        *,
        on_sdk_session_id: Callable[[str], None] | None = None,
    ) -> Iterator[bytes]:
        url = self._url(key, f"/sessions/{session_id}/events")
        sniffed = False
        for chunk in self._transport.stream_get(url):
            if not sniffed and on_sdk_session_id is not None:
                sniffed = self._maybe_sniff(chunk, on_sdk_session_id)
            yield chunk

    def open_event_stream(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        *,
        actor_type: str | None = None,
        actor_id: str | None = None,
    ) -> _EventStream:
        url = self._url(key, f"/sessions/{session_id}/events")
        if not actor_type or not actor_id:
            return cast(_EventStream, self._transport.open_get_stream(url))
        return cast(
            _EventStream,
            self._transport.open_get_stream(
                url,
                headers={ACTOR_TYPE_HEADER: actor_type, ACTOR_ID_HEADER: actor_id},
            ),
        )

    def open_app_events(self, key: RuntimeInstanceKey) -> _EventStream:
        """Open the Node's app-scoped invalidation stream (阶段 C, contract §4.2)."""
        return cast(_EventStream, self._transport.open_get_stream(self._url(key, "/app-events")))

    @staticmethod
    def _maybe_sniff(chunk: bytes, on_sdk_session_id: Callable[[str], None]) -> bool:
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

    def ensure(
        self,
        key: RuntimeInstanceKey,
        *,
        instance_id: str,
        generation: int,
        runtime_env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        # The node derives its own data layout ({apps_root}/{role}/{app_id});
        # the console no longer sends local_data_path over the wire.
        body: dict[str, Any] = {
            "instance_id": instance_id,
            "generation": generation,
        }
        if runtime_env:
            body["runtime_env"] = runtime_env
        return self._transport.post(self._url(key, "/ensure"), body)

    def destroy(
        self,
        key: RuntimeInstanceKey,
        *,
        instance_id: str,
        generation: int,
    ) -> dict[str, Any]:
        return self._transport.post(
            self._url(key, "/destroy"),
            {"instance_id": instance_id, "generation": generation},
        )

    def stop_instance(self, key: RuntimeInstanceKey) -> dict[str, Any]:
        """Instance-level stop (A 方案): kill the running container, keep the data dirs."""
        return self._transport.post(self._url(key, "/instances/stop"), {})

    def set_self_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Push the full self-config snapshot (A 方案下发, 取代周期 config-pull)。"""
        return self._transport.post(f"{self._base}/nodes/self-config", payload)

    def wipe_apps_content(self) -> dict[str, Any]:
        """Wipe ALL app content on the node (containers + {apps_root}/{role}/* dirs).

        Console-gated node-local resource cleanup for unbound physical nodes; never
        touches the control-plane DB. Returns the node's removed-counts payload.
        """
        return self._transport.post(f"{self._base}/nodes/wipe-apps-content", {})

    def recreate(self, key: RuntimeInstanceKey, *, instance_id: str, generation: int) -> dict[str, Any]:
        return self._transport.post(
            self._url(key, "/recreate"),
            {"instance_id": instance_id, "generation": generation},
        )

    def stop(
        self, key: RuntimeInstanceKey, session_id: str, *, run_id: str | None = None, client_message_id: str
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"client_message_id": client_message_id}
        if run_id is not None:
            body["run_id"] = run_id
        return self._transport.post(self._url(key, f"/sessions/{session_id}/stop"), body)

    def resolve_interaction(
        self, key: RuntimeInstanceKey, session_id: str, request_id: str, decision: dict[str, Any]
    ) -> dict[str, Any]:
        return self._transport.post(
            self._url(key, f"/sessions/{session_id}/interactions/{request_id}/resolve"), decision
        )

    def set_permission_mode(
        self, key: RuntimeInstanceKey, session_id: str, mode: SessionPermissionMode, *, client_request_id: str
    ) -> dict[str, Any]:
        return self._transport.post(
            self._url(key, f"/sessions/{session_id}/runtime/permission-mode"),
            {"client_request_id": client_request_id, "mode": mode},
        )

    def set_model(
        self, key: RuntimeInstanceKey, session_id: str, model: str | None, *, client_request_id: str
    ) -> dict[str, Any]:
        return self._transport.post(
            self._url(key, f"/sessions/{session_id}/runtime/model"),
            {"client_request_id": client_request_id, "model": model},
        )

    def list_sessions(self, key: RuntimeInstanceKey) -> Any:
        return self._transport.get(self._url(key, "/sessions"))

    def get_messages(self, key: RuntimeInstanceKey, session_id: str) -> Any:
        return self._transport.get(self._url(key, f"/sessions/{session_id}/messages"))

    def delete_session(self, key: RuntimeInstanceKey, session_id: str) -> Any:
        return self._transport.delete(self._url(key, f"/sessions/{session_id}"))

    def delete_sessions(self, key: RuntimeInstanceKey, session_ids: list[str]) -> Any:
        return self._transport.post(self._url(key, "/sessions/delete-many"), {"session_ids": session_ids})

    def session_run_statuses(self, key: RuntimeInstanceKey, session_ids: list[str]) -> Any:
        return self._transport.post(self._url(key, "/sessions/run-status"), {"session_ids": session_ids})

    def get_attachment_content(
        self,
        key: RuntimeInstanceKey,
        session_id: str,
        message_uuid: str,
        block_index: int,
        *,
        instance_id: str,
        generation: int,
        download: bool,
    ) -> Any:
        query = self._workspace_query(instance_id=instance_id, generation=generation, download=str(download).lower())
        return self._transport.get_raw(
            self._url(key, f"/sessions/{session_id}/messages/{message_uuid}/attachments/{block_index}/content?{query}")
        )

    @staticmethod
    def _workspace_query(*, instance_id: str, generation: int, **values: str | int | bool) -> str:
        return urlencode({"instance_id": instance_id, "generation": generation, **values})

    def list_workspace_entries(
        self,
        key: RuntimeInstanceKey,
        path: str,
        *,
        instance_id: str,
        generation: int,
        cursor: str | None = None,
        limit: int = 200,
    ) -> Any:
        values: dict[str, str | int | bool] = {"path": path, "limit": limit}
        if cursor is not None:
            values["cursor"] = cursor
        query = self._workspace_query(instance_id=instance_id, generation=generation, **values)
        return self._transport.get(self._url(key, f"/workspace/entries?{query}"))

    def read_workspace_file(self, key: RuntimeInstanceKey, path: str, *, instance_id: str, generation: int) -> Any:
        query = self._workspace_query(instance_id=instance_id, generation=generation, path=path)
        return self._transport.get(self._url(key, f"/workspace/file?{query}"))

    def read_workspace_file_raw(
        self,
        key: RuntimeInstanceKey,
        path: str,
        *,
        instance_id: str,
        generation: int,
        if_none_match: str | None = None,
    ) -> Any:
        query = self._workspace_query(instance_id=instance_id, generation=generation, path=path)
        return self._transport.get_raw(self._url(key, f"/workspace/raw?{query}"), if_none_match=if_none_match)

    def write_workspace_file(
        self,
        key: RuntimeInstanceKey,
        path: str,
        content: str,
        *,
        instance_id: str,
        generation: int,
        create_only: bool = False,
        expected_revision: str | None = None,
    ) -> Any:
        query = self._workspace_query(instance_id=instance_id, generation=generation)
        body: dict[str, Any] = {"path": path, "content": content, "create_only": create_only}
        if expected_revision is not None:
            body["expected_revision"] = expected_revision
        return self._transport.put(self._url(key, f"/workspace/file?{query}"), body)

    def create_workspace_directory(
        self,
        key: RuntimeInstanceKey,
        path: str,
        *,
        instance_id: str,
        generation: int,
        parents: bool = False,
    ) -> Any:
        query = self._workspace_query(instance_id=instance_id, generation=generation)
        return self._transport.post(
            self._url(key, f"/workspace/directory?{query}"),
            {"path": path, "parents": parents},
        )

    def delete_workspace_file(self, key: RuntimeInstanceKey, path: str, *, instance_id: str, generation: int) -> Any:
        query = self._workspace_query(instance_id=instance_id, generation=generation, path=path)
        return self._transport.delete(self._url(key, f"/workspace/file?{query}"))

    def delete_workspace_directory(
        self,
        key: RuntimeInstanceKey,
        path: str,
        *,
        instance_id: str,
        generation: int,
        recursive: bool = False,
    ) -> Any:
        query = self._workspace_query(
            instance_id=instance_id,
            generation=generation,
            path=path,
            recursive=str(recursive).lower(),
        )
        return self._transport.delete(self._url(key, f"/workspace/directory?{query}"))

    def rename_workspace_entry(
        self,
        key: RuntimeInstanceKey,
        path: str,
        new_name: str,
        *,
        instance_id: str,
        generation: int,
        overwrite: bool = False,
    ) -> Any:
        query = self._workspace_query(instance_id=instance_id, generation=generation)
        return self._transport.post(
            self._url(key, f"/workspace/rename?{query}"),
            {"path": path, "new_name": new_name, "overwrite": overwrite},
        )

    def move_workspace_entry(
        self,
        key: RuntimeInstanceKey,
        source: str,
        destination: str,
        *,
        instance_id: str,
        generation: int,
        overwrite: bool = False,
    ) -> Any:
        query = self._workspace_query(instance_id=instance_id, generation=generation)
        return self._transport.post(
            self._url(key, f"/workspace/move?{query}"),
            {"source": source, "destination": destination, "overwrite": overwrite},
        )

    def upload_workspace_file(
        self,
        key: RuntimeInstanceKey,
        path: str,
        filename: str,
        content: bytes,
        *,
        instance_id: str,
        generation: int,
    ) -> dict[str, Any]:
        query = self._workspace_query(instance_id=instance_id, generation=generation, path=path)
        return self._transport.upload(self._url(key, f"/workspace/upload?{query}"), filename, content)

    def upload_attachment(
        self,
        key: RuntimeInstanceKey,
        filename: str,
        media_type: str,
        content: bytes,
        *,
        tenant_id: str,
        instance_id: str,
        generation: int,
    ) -> dict[str, Any]:
        query = urlencode(
            {
                "tenant_id": tenant_id,
                "instance_id": instance_id,
                "generation": generation,
            }
        )
        return self._transport.upload(
            self._url(key, f"/attachments/uploads?{query}"),
            filename,
            content,
            media_type=media_type,
        )

    def upload(
        self,
        key: RuntimeInstanceKey,
        filename: str,
        content: bytes,
        *,
        instance_id: str,
        generation: int,
    ) -> dict[str, Any]:
        query = urlencode({"instance_id": instance_id, "generation": generation})
        return self._transport.upload(self._url(key, f"/files?{query}"), filename, content)
