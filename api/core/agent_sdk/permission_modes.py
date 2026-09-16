"""Platform-owned permission modes exposed by AgentForge runtimes.

The Claude SDK supports additional modes, but this module defines the closed
product contract shared by Preview and Published sessions. Keeping it outside the
SDK adapter prevents vendor types from leaking into application policy.
"""

from __future__ import annotations

from typing import Final, Literal, TypeGuard, get_args

# Complete SDK-recognized mode universe. ``dontAsk`` is intentionally internal:
# blocking Service API runs use it temporarily, but users cannot select it.
SdkPermissionMode = Literal["default", "acceptEdits", "plan", "dontAsk", "auto", "bypassPermissions"]
PermissionMode = SdkPermissionMode

# Runtime-advertised modes are capability-based, not the SDK type universe.
SessionPermissionMode = Literal["default", "acceptEdits", "plan", "auto", "bypassPermissions"]

SDK_PERMISSION_MODES: Final[tuple[PermissionMode, ...]] = get_args(PermissionMode)
AVAILABLE_PERMISSION_MODES: Final[tuple[SessionPermissionMode, ...]] = get_args(SessionPermissionMode)
_PERMISSION_MODE_SET: Final[frozenset[str]] = frozenset(SDK_PERMISSION_MODES)
_AVAILABLE_PERMISSION_MODE_SET: Final[frozenset[str]] = frozenset(AVAILABLE_PERMISSION_MODES)


def is_permission_mode(value: object) -> TypeGuard[PermissionMode]:
    """Return whether ``value`` is a platform-recognized SDK permission mode."""
    return isinstance(value, str) and value in _PERMISSION_MODE_SET


def is_available_permission_mode(value: object) -> TypeGuard[SessionPermissionMode]:
    """Return whether the current runtime can safely offer and apply ``value``."""
    return isinstance(value, str) and value in _AVAILABLE_PERMISSION_MODE_SET
