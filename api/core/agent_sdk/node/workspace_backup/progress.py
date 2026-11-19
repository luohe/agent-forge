"""Backup/restore progress reporting into Redis (A 方案：同步扇出 + 进度可续)。

The node already owns a Redis connection (heartbeat/resource watermark), so the
progress carrier is just one more key prefix. Progress is *phase + byte counter*
(never a global percent): pack/upload/download carry exact done/total bytes,
extract is phase-only. Writes are throttled so a small workspace never hammers
Redis, and every key has a TTL so a crashed process cannot leave a stale
"still backing up" forever.
"""

from __future__ import annotations

import json
import time
from typing import Protocol

_REDIS_KEY_TTL_SECONDS = 300
_MIN_REPORT_INTERVAL_SECONDS = 0.5


class ProgressReporter(Protocol):
    def __call__(self, phase: str, done_bytes: int, total_bytes: int) -> None: ...


class RedisBackupProgressRecorder:
    """Throttled writer for ``agent:node:backup:progress:{node}:{app}:{role}``."""

    def __init__(self, redis_client, *, node_id: str, app_id: str, role: str) -> None:
        self._redis = redis_client
        self._key = f"agent:node:backup:progress:{node_id}:{app_id}:{role}"
        self._last_report = 0.0

    def __call__(self, phase: str, done_bytes: int, total_bytes: int) -> None:
        self.report(phase, done_bytes, total_bytes)

    def report(self, phase: str, done_bytes: int, total_bytes: int) -> None:
        now = time.monotonic()
        if now - self._last_report < _MIN_REPORT_INTERVAL_SECONDS:
            return
        self._last_report = now
        try:
            self._redis.set(
                self._key,
                json.dumps(
                    {
                        "phase": phase,
                        "done_bytes": int(done_bytes),
                        "total_bytes": int(total_bytes),
                        "updated_at": int(time.time()),
                    }
                ),
                ex=_REDIS_KEY_TTL_SECONDS,
            )
        except Exception:
            return

    def clear(self) -> None:
        try:
            self._redis.delete(self._key)
        except Exception:
            return


class _CountingReader:
    """Wrap a binary read stream and call ``on_bytes(total_read)`` as it is drained."""

    def __init__(self, stream, on_bytes) -> None:
        self._stream = stream
        self._on_bytes = on_bytes
        self._count = 0

    def read(self, *args):
        data = self._stream.read(*args)
        if data:
            self._count += len(data)
            self._on_bytes(self._count)
        return data

    def __getattr__(self, name):
        return getattr(self._stream, name)


class _CountingWriter:
    """Wrap a binary write stream and call ``on_bytes(total_written)`` as it fills."""

    def __init__(self, stream, on_bytes) -> None:
        self._stream = stream
        self._on_bytes = on_bytes
        self._count = 0

    def write(self, data) -> int:
        written = self._stream.write(data)
        self._count += len(data)
        self._on_bytes(self._count)
        return written

    def __getattr__(self, name):
        return getattr(self._stream, name)


def counting_reader(stream, on_bytes):
    return _CountingReader(stream, on_bytes)


def counting_writer(stream, on_bytes):
    return _CountingWriter(stream, on_bytes)
