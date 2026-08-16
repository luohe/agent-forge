from dataclasses import dataclass
from typing import Any

SessionIdentity = tuple[str, str, str | None]


@dataclass(frozen=True)
class LoadRecord:
    identity: SessionIdentity
    hit: bool
    entries: tuple[dict[str, Any], ...]


class RecordingSessionStore:
    def __init__(self) -> None:
        self.project_keys: list[str] = []
        self.entries: dict[SessionIdentity, list[dict[str, Any]]] = {}
        self.loads: list[LoadRecord] = []

    @staticmethod
    def _identity(key: dict[str, Any]) -> SessionIdentity:
        return (key["project_key"], key["session_id"], key.get("subpath"))

    async def append(self, key, entries) -> None:
        identity = self._identity(key)
        self.project_keys.append(key["project_key"])
        self.entries.setdefault(identity, []).extend(entries)

    async def load(self, key):
        identity = self._identity(key)
        stored_entries = self.entries.get(identity)
        loaded_entries = tuple(stored_entries or ())
        self.loads.append(LoadRecord(identity=identity, hit=stored_entries is not None, entries=loaded_entries))
        return list(loaded_entries) if stored_entries is not None else None

    async def list_subkeys(self, key):
        prefix = (key["project_key"], key["session_id"])
        return [identity[2] for identity in self.entries if identity[:2] == prefix and identity[2] is not None]
