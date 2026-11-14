"""If-Match revision parsing + session-management fault translation (§12)."""

from __future__ import annotations

import pytest

from controllers.common.session_management_http import (
    IfMatchRequiredHTTPError,
    SessionManagementHTTPError,
    parse_if_match_revision,
    translate_session_management_fault,
)
from core.agent_sdk.application.session_management.errors import (
    SessionManagementError,
    SessionNotFound,
    SessionVersionConflict,
)


def test_parse_bare_integer_revision() -> None:
    assert parse_if_match_revision("7") == 7


def test_parse_strips_weak_etag_prefix() -> None:
    assert parse_if_match_revision('W/"7"') == 7


def test_parse_strips_http_etag_quotes() -> None:
    assert parse_if_match_revision('"7"') == 7


def test_parse_whitespace_insensitive() -> None:
    assert parse_if_match_revision("  7  ") == 7


def test_parse_missing_header_requires_if_match() -> None:
    with pytest.raises(IfMatchRequiredHTTPError) as caught:
        parse_if_match_revision(None)
    assert caught.value.code == 400


def test_parse_non_integer_revision_is_a_parse_failure() -> None:
    with pytest.raises(IfMatchRequiredHTTPError):
        parse_if_match_revision("not-an-int")


def test_translate_returns_value_on_success() -> None:
    assert translate_session_management_fault(lambda: 42) == 42


def test_translate_maps_domain_fault_to_http_error() -> None:
    with pytest.raises(SessionManagementHTTPError) as caught:
        translate_session_management_fault(lambda: (_ for _ in ()).throw(SessionNotFound("gone")))

    assert caught.value.code == 404
    assert caught.value.error_code == "session_not_found"
    assert caught.value.description == "gone"
    assert isinstance(caught.value.__cause__, SessionNotFound)


def test_translate_uses_code_when_message_empty() -> None:
    with pytest.raises(SessionManagementHTTPError) as caught:
        translate_session_management_fault(lambda: (_ for _ in ()).throw(SessionVersionConflict()))

    assert caught.value.code == 409
    assert caught.value.error_code == "session_version_conflict"
    assert caught.value.description == "session_version_conflict"


def test_translate_leaves_unrelated_errors_alone() -> None:
    with pytest.raises(RuntimeError):
        translate_session_management_fault(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
