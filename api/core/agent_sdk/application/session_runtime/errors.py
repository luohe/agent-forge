"""Application faults exposed by the shared Agent Session Runtime boundary."""

from __future__ import annotations


class SessionRuntimeError(Exception):
    """Base fault for shared session runtime use cases."""


class RuntimeTargetNotFound(SessionRuntimeError):  # noqa: N818
    """The authenticated principal cannot resolve the requested Agent/App."""


class SessionNotFound(SessionRuntimeError):  # noqa: N818
    """The session does not exist or is not owned by the principal."""


class AgentNotPublished(SessionRuntimeError):  # noqa: N818
    """The Agent has no published runtime configuration."""


class PublishedRuntimeUnsupported(SessionRuntimeError):  # noqa: N818
    """The published data layer cannot yet provide a frozen configuration."""


class InstanceInitializing(SessionRuntimeError):  # noqa: N818
    """The instance is being provisioned or rebuilt."""


class InstanceMaintenance(SessionRuntimeError):  # noqa: N818
    """The instance is in operator-controlled maintenance mode."""


class InstanceUnavailable(SessionRuntimeError):  # noqa: N818
    """The instance cannot currently serve runtime requests."""


class UnsupportedRuntimeCommand(SessionRuntimeError):  # noqa: N818
    """The requested command is outside the currently supported capability set."""


class UnsupportedAttachment(SessionRuntimeError):  # noqa: N818
    """Message attachments are not consumed by the runtime yet."""


class RuntimeContainerGone(SessionRuntimeError):  # noqa: N818
    """The node observed that the bound runtime container no longer exists."""


class ApprovalAuthorityTransferred(SessionRuntimeError):  # noqa: N818
    """The principal answering/controlling is not the current takeover holder (决策 4)."""


class InteractionNotFound(SessionRuntimeError):  # noqa: N818
    """No pending interaction for this request_id (never existed)."""


class InteractionAlreadyResolved(SessionRuntimeError):  # noqa: N818
    """The interaction was already answered (idempotent: first answer wins)."""


class RuntimeControlRejected(SessionRuntimeError):  # noqa: N818
    """A model / permission-mode switch was rejected (not in the role's allowed set)."""


class SessionBusy(SessionRuntimeError):  # noqa: N818
    """The session already has an active atomic Run."""


class RunNotActive(SessionRuntimeError):  # noqa: N818
    """The targeted Run is no longer active for the session."""


class RuntimeProtocolViolation(SessionRuntimeError):  # noqa: N818
    """The runtime transport returned inconsistent Run or Session identity."""
