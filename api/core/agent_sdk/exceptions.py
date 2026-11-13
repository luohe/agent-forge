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


class AppInstanceConfigFault(AppInstanceError):  # noqa: N818
    """The bound node permanently rejected the lifecycle request (HTTP 409).

    The instance row carries a terminal ``fault_code`` (the node rejected the
    lifecycle body or runtime env). Retrying cannot succeed until the deployment
    is fixed; only an explicit user action (config save / publish / manual
    restart) re-arms one attempt. Distinct from ``AppInstanceUnavailable`` so the
    UI can show a terminal failure notice instead of a starting spinner.
    """

    code = "app_instance_config_fault"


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


class NodeLifecycleFault(AgentSDKError):
    """Base for Node Agent lifecycle endpoint (ensure/destroy/recreate) rejections.

    Raised by ``NodeAgentClient``/``NodeHttpTransport`` after translating the
    node's stable wire ``code``, so lifecycle callers can tell permanent faults
    and superseded operations apart from transient ones (network, 5xx,
    ``runner_starting``) which keep their original retry semantics.
    """

    def __init__(self, code: str, path: str = "") -> None:
        super().__init__(f"node lifecycle rejected ({code}) {path}".rstrip())
        self.code = code
        self.path = path


class NodeConfigFault(NodeLifecycleFault):  # noqa: N818
    """Permanent node-side rejection; retrying cannot succeed until the deployment is fixed.

    Wire sources: 400 ``invalid_lifecycle_body`` / ``forbidden_runtime_env`` /
    ``invalid_runtime_role`` / ``invalid_data_path`` (legacy code, mapped so a
    stale node during lockstep deploy still classifies correctly).
    """


class NodeStaleOperation(NodeLifecycleFault):  # noqa: N818
    """The target instance is superseded or unknown server-side; the operation is a no-op.

    Wire sources: 409 ``runtime_identity_conflict`` / ``stale_runtime_instance``.
    For ensure this means another generation won the race; for destroy/cleanup it
    means there is nothing left on the node to remove.
    """
