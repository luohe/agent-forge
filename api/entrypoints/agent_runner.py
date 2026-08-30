"""Agent Runner entrypoint — the container's :8080 process (§5, G-8/G-11).

Runs inside the App container. It is the composition root that wires Task 4's
``SessionRegistry`` (one ``SessionActor`` per Session) to Task 5's
``ClaudeAgentSdkRuntime`` (the real SDK client) and Task 6's HTTP surface, then
serves it with aiohttp on ``0.0.0.0:8080`` (the Node Agent binds this to a random
``127.0.0.1`` host port).

Everything the container needs is injected via environment by the Node Agent
(G-8/G-12): the per-container Bearer token, the workspace/claude paths, and the
Provider credentials (which the SDK subprocess reads from its own env — never
written to disk here). This module never imports ``claude_agent_sdk`` directly;
the SDK stays behind the Task 5 adapter so the import-boundary scan holds.
"""

from __future__ import annotations

import os

from aiohttp import web

from core.agent_sdk.adapters.claude_agent_sdk_runtime import (
    ClaudeAgentSdkRuntime,
    ClaudeSdkSessionReader,
    RuntimeLaunchRequest,
    build_options,
)
from core.agent_sdk.application.runner.http_surface import create_runner_app
from core.agent_sdk.application.runner.sdk_runtime_port import SdkRuntimePort
from core.agent_sdk.application.runner.session_registry import SessionRegistry

_DEFAULT_WORKSPACE = "/app-data/workspace"
_DEFAULT_CLAUDE_CONFIG = "/app-data/claude"
_DEFAULT_PORT = 8080


def build_registry(*, workspace: str, claude_config_dir: str, model: str | None) -> SessionRegistry:
    """Wire a SessionRegistry whose actors open real SDK sessions for this App."""
    runtime = ClaudeAgentSdkRuntime()

    def runtime_factory(_session_id: str) -> SdkRuntimePort:
        return runtime

    def options_factory(session_id: str):
        return build_options(
            RuntimeLaunchRequest(
                session_id=session_id,
                model=model,
                cwd=workspace,
                claude_config_dir=claude_config_dir,
            )
        )

    return SessionRegistry(runtime_factory=runtime_factory, options_factory=options_factory)


def build_app() -> web.Application:
    """Assemble the Runner app from injected environment (called by ``main``)."""
    token = os.environ.get("AGENT_RUNNER_TOKEN")
    if not token:
        raise SystemExit("AGENT_RUNNER_TOKEN is required (per-container Bearer token)")

    workspace = os.environ.get("AGENT_RUNNER_WORKSPACE", _DEFAULT_WORKSPACE)
    claude_config_dir = os.environ.get("CLAUDE_CONFIG_DIR", _DEFAULT_CLAUDE_CONFIG)
    # ANTHROPIC_MODEL is the name the Node Agent forwards into the container
    # (its _provider_env whitelist); accept it as a fallback so the configured
    # model reaches the Runner without plumbing a second env name end to end.
    model = os.environ.get("AGENT_RUNNER_MODEL") or os.environ.get("ANTHROPIC_MODEL") or None

    registry = build_registry(workspace=workspace, claude_config_dir=claude_config_dir, model=model)
    session_reader = ClaudeSdkSessionReader(directory=workspace)
    return create_runner_app(registry=registry, token=token, session_reader=session_reader)


def main() -> None:
    port = int(os.environ.get("AGENT_RUNNER_PORT", str(_DEFAULT_PORT)))
    # Bind all interfaces inside the container; the Node Agent maps this to a
    # random 127.0.0.1 host port (contract §5), so it is not publicly exposed.
    web.run_app(build_app(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
