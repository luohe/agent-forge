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

import json
import logging
import os
from typing import Any

from aiohttp import web

from core.agent_sdk.adapters.claude_agent_sdk_runtime import (
    ClaudeAgentSdkRuntime,
    ClaudeSdkSessionReader,
    RuntimeLaunchRequest,
    build_options,
)
from core.agent_sdk.adapters.node_completion_reporter import NodeCompletionReporter
from core.agent_sdk.adapters.node_dify_tool_invoker import NodeDifyToolInvoker
from core.agent_sdk.adapters.node_event_reporter import NodeEventReporter
from core.agent_sdk.adapters.node_knowledge_invoker import NodeKnowledgeInvoker
from core.agent_sdk.application.runner.http_surface import create_runner_app
from core.agent_sdk.application.runner.sdk_runtime_port import SdkRuntimePort
from core.agent_sdk.application.runner.session_registry import SessionRegistry
from core.agent_sdk.application.runner.trigger_instruction_store import TriggerInstructionStore

logger = logging.getLogger(__name__)


def _merge_system_prompt(persona: object, trigger_instruction: str | None) -> str | None:
    """Join the agent persona and a session's standing trigger prompt."""
    parts: list[str] = []
    if isinstance(persona, str) and persona.strip():
        parts.append(persona.strip())
    if trigger_instruction and trigger_instruction.strip():
        parts.append(trigger_instruction.strip())
    return "\n\n".join(parts) or None


_DEFAULT_WORKSPACE = "/app-data/workspace"
_DEFAULT_CLAUDE_CONFIG = "/app-data/claude"
_DEFAULT_PORT = 8080

# The Node Agent forwards the per-agent launch knobs (system prompt append, tool
# whitelist, turn/effort caps) as one JSON env var so the whole config crosses the
# container boundary without a bespoke env name per field.
_LAUNCH_CONFIG_ENV = "AGENT_RUNNER_LAUNCH_CONFIG"
# Session reclamation thresholds (seconds), overridable per-container via env.
_IDLE_RECLAIM_ENV = "AGENT_RUNNER_IDLE_RECLAIM_SECONDS"
_STUCK_RECLAIM_ENV = "AGENT_RUNNER_STUCK_RECLAIM_SECONDS"
# Idle threshold lowered for end-to-end reclamation verification: sessions that
# settle and stay quiet ~30s are reclaimed instead of the default 5 minutes.
_IDLE_RECLAIM_DEFAULT = 30.0
_STUCK_RECLAIM_DEFAULT = 600.0


def _env_float(name: str, default: float) -> float:
    """Tolerantly read a positive float env var; fall back to ``default``."""
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Ignoring malformed %s=%r", name, raw)
        return default
    return value if value > 0 else default


def load_launch_config(raw: str | None) -> dict[str, Any] | None:
    """Parse the injected launch-config JSON; tolerate a missing/malformed value.

    A boot must never fail because the launch config is absent or corrupt — the
    agent then simply launches with container defaults (full tools, no persona).
    """
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        logger.warning("Ignoring malformed %s", _LAUNCH_CONFIG_ENV)
        return None
    return parsed if isinstance(parsed, dict) else None


def build_registry(
    *,
    workspace: str,
    claude_config_dir: str,
    model: str | None,
    launch_config: dict[str, Any] | None = None,
    completion_callback=None,
    dify_tool_invoker=None,
    knowledge_invoker=None,
    idle_reclaim_seconds: float = 300.0,
    stuck_reclaim_seconds: float = 600.0,
    app_id: str | None = None,
    runtime_role: str | None = None,
    app_event_reporter=None,
) -> SessionRegistry:
    """Wire a SessionRegistry whose actors open real SDK sessions for this App."""
    runtime = ClaudeAgentSdkRuntime()
    launch = launch_config or {}
    # Read on every actor open, including /events and chat after a restart.
    trigger_instructions = TriggerInstructionStore(claude_config_dir)

    def runtime_factory(_session_id: str) -> SdkRuntimePort:
        return runtime

    def options_factory(session_id: str):
        return build_options(
            RuntimeLaunchRequest(
                session_id=session_id,
                model=model,
                cwd=workspace,
                claude_config_dir=claude_config_dir,
                system_prompt_append=_merge_system_prompt(
                    launch.get("system_prompt_append"),
                    trigger_instructions.read(session_id),
                ),
                allowed_tools=launch.get("allowed_tools"),
                auto_approved_tools=launch.get("auto_approved_tools"),
                max_turns=launch.get("max_turns"),
                effort=launch.get("effort"),
                permission_mode=launch.get("permission_mode"),
                dify_tools=launch.get("dify_tools"),
                dify_tool_invoker=dify_tool_invoker,
                knowledge_tools=launch.get("knowledge_tools"),
                knowledge_tool_invoker=knowledge_invoker.search if knowledge_invoker is not None else None,
                eager_knowledge_queries=launch.get("eager_knowledge_queries"),
                knowledge_eager_invoker=knowledge_invoker.eager if knowledge_invoker is not None else None,
            )
        )

    return SessionRegistry(
        runtime_factory=runtime_factory,
        options_factory=options_factory,
        trigger_instruction_store=trigger_instructions,
        completion_callback=completion_callback,
        idle_reclaim_seconds=idle_reclaim_seconds,
        stuck_reclaim_seconds=stuck_reclaim_seconds,
        app_id=app_id,
        runtime_role=runtime_role,
        app_event_reporter=app_event_reporter,
    )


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
    launch_config = load_launch_config(os.environ.get(_LAUNCH_CONFIG_ENV))
    completion_callback = None
    completion_env = {
        name: os.environ.get(name)
        for name in (
            "AGENT_NODE_CALLBACK_URL",
            "AGENT_RUNTIME_APP_ID",
            "AGENT_RUNTIME_ROLE",
            "AGENT_RUNTIME_INSTANCE_ID",
            "AGENT_RUNTIME_GENERATION",
            "AGENT_RUNNER_TOKEN",
        )
    }
    if all(completion_env.values()):
        completion_callback = NodeCompletionReporter(
            node_url=completion_env["AGENT_NODE_CALLBACK_URL"] or "",
            app_id=completion_env["AGENT_RUNTIME_APP_ID"] or "",
            runtime_role=completion_env["AGENT_RUNTIME_ROLE"] or "",
            instance_id=completion_env["AGENT_RUNTIME_INSTANCE_ID"] or "",
            generation=int(completion_env["AGENT_RUNTIME_GENERATION"] or "0"),
            token=completion_env["AGENT_RUNNER_TOKEN"] or "",
        )

    node_url = completion_env["AGENT_NODE_CALLBACK_URL"]
    app_id = completion_env["AGENT_RUNTIME_APP_ID"]
    runtime_role = completion_env["AGENT_RUNTIME_ROLE"]
    instance_id = completion_env["AGENT_RUNTIME_INSTANCE_ID"]
    generation_str = completion_env["AGENT_RUNTIME_GENERATION"]
    runner_token = completion_env["AGENT_RUNNER_TOKEN"]
    dify_tool_invoker = (
        NodeDifyToolInvoker(
            node_url=node_url or "",
            app_id=app_id or "",
            runtime_role=runtime_role or "",
            instance_id=instance_id or "",
            generation=int(generation_str) if generation_str else 0,
            token=runner_token or "",
        )
        if node_url and app_id and runtime_role and runner_token
        else None
    )
    knowledge_invoker = (
        NodeKnowledgeInvoker(
            node_url=node_url or "",
            app_id=app_id or "",
            runtime_role=runtime_role or "",
            instance_id=instance_id or "",
            generation=int(generation_str) if generation_str else 0,
            token=runner_token or "",
        )
        if node_url and app_id and runtime_role and runner_token
        else None
    )
    event_reporter = (
        NodeEventReporter(
            node_url=node_url or "",
            app_id=app_id or "",
            runtime_role=runtime_role or "",
            instance_id=instance_id or "",
            generation=int(generation_str) if generation_str else 0,
            token=runner_token or "",
        )
        if node_url and app_id and runtime_role and runner_token
        else None
    )

    registry = build_registry(
        workspace=workspace,
        claude_config_dir=claude_config_dir,
        model=model,
        launch_config=launch_config,
        completion_callback=completion_callback,
        dify_tool_invoker=dify_tool_invoker,
        knowledge_invoker=knowledge_invoker,
        idle_reclaim_seconds=_env_float(_IDLE_RECLAIM_ENV, _IDLE_RECLAIM_DEFAULT),
        stuck_reclaim_seconds=_env_float(_STUCK_RECLAIM_ENV, _STUCK_RECLAIM_DEFAULT),
        app_id=app_id or None,
        runtime_role=runtime_role or None,
        app_event_reporter=event_reporter,
    )
    session_reader = ClaudeSdkSessionReader(directory=workspace)
    app = create_runner_app(registry=registry, token=token, session_reader=session_reader)
    # Reclamation is background-driven: a single semi-lazy scheduler task sweeps
    # settled-and-idle sessions once they pass the idle threshold. Start it with
    # the app and cancel it on shutdown so no orphaned task survives teardown.
    # Both aiohttp signals await their handlers, so these are trimmed to
    # empty async thunks wrapping the registry's non-coroutine start/stop calls.

    async def _start(_app: web.Application) -> None:
        registry.start_reclaim_scheduler()

    async def _stop(_app: web.Application) -> None:
        await registry.stop_reclaim_scheduler()
        # aiohttp is no longer accepting requests. Give each actor its forced
        # cleanup retry, then drain detached disconnect/completion/event tasks
        # before the event loop and container exit.
        await registry.close_all()

    app.on_startup.append(_start)
    app.on_cleanup.append(_stop)
    return app


def main() -> None:
    port = int(os.environ.get("AGENT_RUNNER_PORT", str(_DEFAULT_PORT)))
    # The Runner is the App container's sole process, logged to stdout (captured
    # by the Node Agent). No handler is configured anywhere else, so install a
    # visible INFO stream for the reclamation diagnostics below.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # Bind all interfaces inside the container; the Node Agent maps this to a
    # random 127.0.0.1 host port (contract §5), so it is not publicly exposed.
    web.run_app(build_app(), host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
