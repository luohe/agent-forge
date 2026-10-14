"""Platform-owned permission modes exposed by AgentForge runtimes.

The Claude SDK supports additional modes, but this module defines the closed
product contract shared by Preview and Published sessions. Keeping it outside the
SDK adapter prevents vendor types from leaking into application policy.
"""

from __future__ import annotations

from typing import Final, Literal, TypeGuard, get_args

# Complete SDK-recognized mode universe.
SdkPermissionMode = Literal["default", "acceptEdits", "plan", "dontAsk", "auto", "bypassPermissions"]
PermissionMode = SdkPermissionMode

# Modes a user can switch to during a live Preview or Published session.
# ``dontAsk`` stays off this menu: it denies unapproved tools instead of showing
# the permission card, so it is a saved launch default rather than a mid-chat choice.
SessionPermissionMode = Literal["default", "acceptEdits", "plan", "auto", "bypassPermissions"]

# Modes that may be stored on the agent and applied when a session starts.
# ``dontAsk`` is included so an unattended agent can deny anything that was not
# pre-approved without waiting for a person.
LaunchPermissionMode = Literal["default", "acceptEdits", "plan", "auto", "bypassPermissions", "dontAsk"]

SDK_PERMISSION_MODES: Final[tuple[PermissionMode, ...]] = get_args(PermissionMode)
AVAILABLE_PERMISSION_MODES: Final[tuple[SessionPermissionMode, ...]] = get_args(SessionPermissionMode)
LAUNCH_PERMISSION_MODES: Final[tuple[LaunchPermissionMode, ...]] = get_args(LaunchPermissionMode)
_PERMISSION_MODE_SET: Final[frozenset[str]] = frozenset(SDK_PERMISSION_MODES)
_AVAILABLE_PERMISSION_MODE_SET: Final[frozenset[str]] = frozenset(AVAILABLE_PERMISSION_MODES)
_LAUNCH_PERMISSION_MODE_SET: Final[frozenset[str]] = frozenset(LAUNCH_PERMISSION_MODES)


def is_permission_mode(value: object) -> TypeGuard[PermissionMode]:
    """Return whether ``value`` is a platform-recognized SDK permission mode."""
    return isinstance(value, str) and value in _PERMISSION_MODE_SET


def is_available_permission_mode(value: object) -> TypeGuard[SessionPermissionMode]:
    """Return whether the current runtime can safely offer and apply ``value``."""
    return isinstance(value, str) and value in _AVAILABLE_PERMISSION_MODE_SET


def is_launch_permission_mode(value: object) -> TypeGuard[LaunchPermissionMode]:
    """Return whether ``value`` may be stored and used as a session's launch mode."""
    return isinstance(value, str) and value in _LAUNCH_PERMISSION_MODE_SET
