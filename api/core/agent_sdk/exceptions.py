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


class CredentialError(AgentSDKError):
    """Base exception for credential lookup failures."""


class CredentialNotFoundError(CredentialError):
    """No Anthropic credential is available for the tenant or environment."""
