"""Shared session-management HTTP error translation + If-Match revision parsing.

Both the Console (Preview) and Web (Published) controllers map the same domain
faults (``core.agent_sdk.application.session_management.errors``) to the same
wire error body, so a management fault cannot surface differently across the two
surfaces. A single dynamic ``SessionManagementHTTPError`` renders the domain
error's ``code``/``status`` verbatim (contract §12), keeping the error dictionary
in one place instead of a per-error class explosion.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from core.agent_sdk.application.session_management.errors import SessionManagementError
from libs.exception import BaseHTTPException


class SessionManagementHTTPError(BaseHTTPException):
    """Renders one session-management domain fault as the wire error body.

    The domain error carries the stable wire ``code`` and HTTP ``status``; the
    message is the domain error's own message (falling back to the code).
    """

    error_code = "session_management_error"
    description = "Session management operation failed."
    code = 500

    def __init__(self, exc: SessionManagementError) -> None:
        self.error_code = exc.code
        self.code = exc.status
        self.description = str(exc) or exc.code
        super().__init__()


class IfMatchRequiredHTTPError(BaseHTTPException):
    error_code = "if_match_required"
    description = "The If-Match revision header is required and must be a bare integer revision."
    code = 400


def parse_if_match_revision(raw: str | None) -> int:
    """Parse the opaque Catalog/Group revision carried in ``If-Match``.

    The client sends the raw revision string (no HTTP entity-tag quotes); parse
    with ``int()``. Missing / non-integer → 400. A *stale* revision is not a
    parse failure — the facade's CAS returns the domain ``session_version_conflict``
    (409) via :func:`translate_session_management_fault`.
    """
    if raw is None:
        raise IfMatchRequiredHTTPError()
    value = raw.strip()
    if value.startswith("W/"):
        value = value[2:].strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    try:
        return int(value)
    except ValueError:
        raise IfMatchRequiredHTTPError() from None


def translate_session_management_fault(call: Callable[[], Any]) -> Any:
    """Run a management use case, mapping its domain fault to an HTTP error."""
    try:
        return call()
    except SessionManagementError as exc:
        raise SessionManagementHTTPError(exc) from exc
