"""Contract-layer tests for Agent Session Management.

Lock the in-memory DTO shapes, title normalization and the signed keyset cursor
that the facade and adapters depend on. These are backend-neutral: no SQL, no
HTTP, no ``claude_agent_sdk`` import (hard replaceability boundary per the data
TRD).
"""

from __future__ import annotations

from datetime import datetime

import pytest

from core.agent_sdk.application.session_management.contracts import (
    DEFAULT_SESSION_TITLE,
    AgentSessionStatus,
    GroupFilter,
    SessionCursor,
    SessionScope,
    decode_session_cursor,
    encode_session_cursor,
    normalize_title,
)
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole

_T0 = datetime(2026, 11, 15, 10, 0, 0)


def _scope() -> SessionScope:
    return SessionScope(tenant_id="tenant-1", app_id="app-1", runtime_role=RuntimeRole.PREVIEW)


def _cursor(**overrides) -> SessionCursor:
    scope = _scope()
    fields: dict = {
        "tenant_id": scope.tenant_id,
        "app_id": scope.app_id,
        "runtime_role": scope.runtime_role,
        "lifecycle": AgentSessionStatus.ACTIVE,
        "last_activity_at": _T0,
        "id": "session-1",
    }
    fields.update(overrides)
    return SessionCursor(**fields)


# ---------------------------------------------------------------------------
# normalize_title
# ---------------------------------------------------------------------------


def test_normalize_title_nfkc_strip_casefold():
    assert normalize_title("  我的　会话  ") == "我的 会话"
    assert normalize_title("Hello World") == "hello world"
    # Full-width latin -> half-width via NFKC.
    assert normalize_title("ＡＢＣ") == "abc"


def test_default_session_title_is_stable():
    assert DEFAULT_SESSION_TITLE == "未命名会话"


# ---------------------------------------------------------------------------
# SessionCursor signing / round-trip
# ---------------------------------------------------------------------------


def test_cursor_round_trips_without_secret():
    cursor = _cursor()
    raw = encode_session_cursor(cursor)
    assert decode_session_cursor(raw) == cursor


def test_cursor_round_trips_with_secret():
    cursor = _cursor()
    raw = encode_session_cursor(cursor, secret="s3cret")
    assert decode_session_cursor(raw, secret="s3cret") == cursor


def test_cursor_signature_rejects_tampering():
    raw = encode_session_cursor(_cursor(), secret="s3cret")
    body, _, signature = raw.rpartition(".")
    tampered = f"{body}.{signature[::-1]}"
    with pytest.raises(ValueError):
        decode_session_cursor(tampered, secret="s3cret")


def test_cursor_requires_signature_when_secret_configured():
    raw = encode_session_cursor(_cursor())  # unsigned
    with pytest.raises(ValueError):
        decode_session_cursor(raw, secret="s3cret")


def test_cursor_rejects_unknown_version():
    cursor = _cursor(version=99)
    with pytest.raises(ValueError):
        decode_session_cursor(encode_session_cursor(cursor))


def test_cursor_matches_binds_scope_and_filters():
    a = _cursor()
    assert a.matches(_cursor()) is True
    # Different scope / lifecycle / filter is a mismatch.
    assert a.matches(_cursor(app_id="app-2")) is False
    assert a.matches(_cursor(lifecycle=AgentSessionStatus.ARCHIVED)) is False
    assert a.matches(_cursor(group_filter=GroupFilter.UNGROUPED)) is False
    # last_activity_at / id are the boundary, not identity, so they may differ.
    assert a.matches(_cursor(last_activity_at=datetime(2026, 1, 1), id="session-2")) is True
