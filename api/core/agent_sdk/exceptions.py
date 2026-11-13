from __future__ import annotations


class AgentSDKError(Exception):
    """Base exception for Agent SDK execution modules."""


class AgentConfigError(AgentSDKError):
    """Active Agent config snapshot is not runnable (missing model or prompt)."""


class AdapterError(AgentSDKError):
    """Base exception for Claude CLI adapter failures."""


class AdapterStartError(AdapterError):
    """Claude CLI could not be started."""


class AdapterProcessError(AdapterError):
    """Claude CLI exited with an unsuccessful status."""


class AdapterTimeoutError(AdapterError):
    """Claude CLI produced no output within the configured idle timeout."""


class WorkspaceError(AgentSDKError):
    """Base exception for workspace failures."""


class WorkspacePathError(WorkspaceError):
    """Workspace path input is invalid."""


class PathOutsideApp(WorkspacePathError):  # noqa: N818
    """A requested path escapes the App's data directory (traversal or symlink).

    Raised by the Node Agent's ``LocalFileStore`` when a resolved real path lands
    outside ``/export/agent-apps/{app_id}``. The name is a domain term (contract:
    path containment) and is asserted by name in tests, so the N818 ``Error``
    suffix convention is waived here as with the other ``AppInstance*`` faults.
    """


class CredentialError(AgentSDKError):
    """Base exception for credential lookup failures."""


class CredentialNotFoundError(CredentialError):
    """No Anthropic credential is available for the tenant or environment."""


class AppInstanceError(AgentSDKError):
    """Base for App container runtime instance faults.

    Each subclass carries the wire ``code`` from the Preview error-code table
    (session contract §3.3) so the Console API boundary can translate the
    exception to its HTTP status + code without a separate lookup.
    """

    code: str = "app_instance_error"


class AppInstanceUnavailable(AppInstanceError):  # noqa: N818
    """Bound node/container is offline or unhealthy; retry later (HTTP 409)."""

    code = "app_instance_unavailable"


class AppInstanceMaintenance(AppInstanceError):  # noqa: N818
    """Over-quota maintenance mode; only file deletion is allowed (HTTP 409)."""

    code = "app_instance_maintenance"


class AppInstanceInitializing(AppInstanceError):  # noqa: N818
    """Instance is still being provisioned; the client should wait/poll (HTTP 409).

    Distinct from ``AppInstanceUnavailable`` so the UI can show a "starting"
    notice (retryable, expected) rather than a failure notice.
    """

    code = "app_instance_initializing"


class SessionIncompatible(AppInstanceError):  # noqa: N818
    """Session is incompatible with the current container/SDK version (HTTP 409)."""

    code = "session_incompatible"


class AccessRevoked(AppInstanceError):  # noqa: N818
    """Tenant/owner/Agent authorization is revoked or mismatched (HTTP 404)."""

    code = "access_revoked"


class RunnerContainerGone(AgentSDKError):  # noqa: N818
    """The node reports a serviceable App's container is physically gone.

    Raised by ``NodeAgentClient`` when a node hop answers 409
    ``runner_container_gone`` — the container a serviceable (READY) row points at
    was removed out-of-band (docker rm mid-session, host prune) while the node
    process kept running, so its stale ref was dropped. Deliberately NOT an
    ``AppInstanceError``: those are driven by the DB status column, whereas this is
    a physical fact the node observed. The Console catches it to flip the row
    UNAVAILABLE, trigger a credentialed rebuild, and report initializing — the
    event that the DB state machine was otherwise missing (缺口 A).
    """

    code = "runner_container_gone"
