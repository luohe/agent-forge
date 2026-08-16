from typing import Any


class RecordingSessionStore:
    def __init__(self) -> None:
        self.project_keys: list[str] = []
        self.entries: dict[tuple[str, str, str | None], list[dict[str, Any]]] = {}
        self.loaded_keys: list[tuple[str, str, str | None]] = []

    @staticmethod
    def _identity(key: dict[str, Any]) -> tuple[str, str, str | None]:
        return (key["project_key"], key["session_id"], key.get("subpath"))

    async def append(self, key, entries) -> None:
        identity = self._identity(key)
        self.project_keys.append(key["project_key"])
        self.entries.setdefault(identity, []).extend(entries)

    async def load(self, key):
        identity = self._identity(key)
        self.loaded_keys.append(identity)
        entries = self.entries.get(identity)
        return list(entries) if entries is not None else None

    async def list_subkeys(self, key):
        prefix = (key["project_key"], key["session_id"])
        return [identity[2] for identity in self.entries if identity[:2] == prefix and identity[2] is not None]
