"""NodeAgentClient → SkillWorkspacePort adapter."""

from __future__ import annotations

from typing import Any

import httpx

from core.agent_sdk.adapters.node_agent_client import NodeAgentClient
from core.agent_sdk.application.session_runtime.contracts import RuntimeInstanceKey


def _directory_segments(path: str) -> list[str]:
    return [part for part in path.replace("\\", "/").split("/") if part not in ("", ".")]


class NodeSkillWorkspace:
    def __init__(
        self,
        client: NodeAgentClient,
        *,
        key: RuntimeInstanceKey,
        instance_id: str,
        generation: int,
    ) -> None:
        self._client = client
        self._key = key
        self._instance_id = instance_id
        self._generation = generation

    def list_entries(self, path: str) -> list[dict[str, Any]]:
        page = self._client.list_workspace_entries(
            self._key,
            path,
            instance_id=self._instance_id,
            generation=self._generation,
        )
        if isinstance(page, dict):
            entries = page.get("entries") or page.get("items") or []
            return [item for item in entries if isinstance(item, dict)]
        if isinstance(page, list):
            return [item for item in page if isinstance(item, dict)]
        return []

    def read_text(self, path: str) -> str | None:
        try:
            raw = self._client.read_workspace_file_raw(
                self._key,
                path,
                instance_id=self._instance_id,
                generation=self._generation,
            )
        except Exception:
            return None
        if raw is None:
            return None
        # ``get_raw`` returns the live httpx.Response; decode the body here so
        # reconcile can compare ``.agentforge-package-id`` markers. Treating the
        # Response as opaque used to yield marker=None and skip version replaces
        # as "unmanaged" directories.
        if isinstance(raw, httpx.Response):
            if raw.status_code >= 400:
                return None
            return raw.content.decode("utf-8", errors="replace")
        if isinstance(raw, bytes):
            return raw.decode("utf-8", errors="replace")
        if isinstance(raw, dict):
            content = raw.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, bytes):
                return content.decode("utf-8", errors="replace")
        if isinstance(raw, str):
            return raw
        return None

    def write_text(self, path: str, content: str) -> None:
        self._client.write_workspace_file(
            self._key,
            path,
            content,
            instance_id=self._instance_id,
            generation=self._generation,
        )

    def upload_bytes(self, path: str, filename: str, content: bytes) -> None:
        self._client.upload_workspace_file(
            self._key,
            path,
            filename,
            content,
            instance_id=self._instance_id,
            generation=self._generation,
        )

    def delete_directory(self, path: str, *, recursive: bool = True) -> None:
        self._client.delete_workspace_directory(
            self._key,
            path,
            instance_id=self._instance_id,
            generation=self._generation,
            recursive=recursive,
        )

    def create_directory(self, path: str, *, parents: bool = True) -> None:
        """Create ``path`` on the Node workspace.

        SecurePosixWorkspaceStore rejects ``parents=True`` (422
        ``workspace_operation_unsupported``). Skill reconcile needs mkdir -p
        semantics for ``.claude/skills/<name>/...``, so expand parents into
        single-level creates and treat "already exists" as success.
        """
        segments = _directory_segments(path)
        if not segments:
            return
        targets = (
            ["/".join(segments[:index]) for index in range(1, len(segments) + 1)]
            if parents
            else ["/".join(segments)]
        )
        for current in targets:
            try:
                self._client.create_workspace_directory(
                    self._key,
                    current,
                    instance_id=self._instance_id,
                    generation=self._generation,
                    parents=False,
                )
            except httpx.HTTPStatusError as error:
                if parents and error.response is not None and error.response.status_code == 409:
                    continue
                raise
