"""config_injection — translate an Agent's ``AgentSoulConfig`` into what the
container runtime needs to run *as that agent* (第二期配置注入第一刀).

The first-phase container chain only injected a model string; every other knob
(system prompt, tools, turn/effort caps, per-tenant credentials, declared env
vars) stayed at their hardcoded / node-level defaults. This module is the
config-resolution layer the decision record calls for: two pure translators that
turn a resolved ``AgentSoulConfig`` (+ credentials resolved outside) into

1. the **container env increment** (:func:`build_runtime_env`) the Node Agent
   injects at ensure time — model name, Anthropic key/url, and declared
   ``env.variables``; and
2. the backend-neutral **launch knobs** (:func:`build_launch_options_config`) the
   in-container Runner feeds to ``build_options`` — append-style system prompt,
   tool whitelist, ``max_turns``, ``effort``.

Both are side-effect free (no DB, no SDK, no Docker) so they are unit-tested in
isolation and reused by the provisioning path and the Runner composition root.

Scope (决策 agent-config-injection-decisions, 稳妥切片): L1/L2 structured
injection plus the initial ``permission_mode`` now that the HITL reverse channel
is available. Runtime mode changes remain a separate SessionActor control path.
"""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass
from typing import Final

from core.agent_sdk.permission_modes import LaunchPermissionMode
from models.agent_config_entities import AgentSoulConfig

# The env name the in-container Runner reads the model from (agent_runner reads
# AGENT_RUNNER_MODEL first, then ANTHROPIC_MODEL). Keep it in one place so the
# provisioning side and the Runner side never drift.
RUNTIME_ENV_MODEL: Final[str] = "AGENT_RUNNER_MODEL"
# The env name carrying the SDK launch knobs as one JSON blob (system prompt
# append, tool whitelist, turn/effort caps); agent_runner.load_launch_config reads it.
RUNTIME_ENV_LAUNCH_CONFIG: Final[str] = "AGENT_RUNNER_LAUNCH_CONFIG"
_ENV_API_KEY: Final[str] = "ANTHROPIC_API_KEY"
_ENV_AUTH_TOKEN: Final[str] = "ANTHROPIC_AUTH_TOKEN"
_ENV_BASE_URL: Final[str] = "ANTHROPIC_BASE_URL"

# Env names the platform owns: a tenant's declared env.variables must never
# clobber these (that would let a tenant redirect its own key or model, or
# tamper with the resolved launch knobs).
_RESERVED_ENV_NAMES: Final[frozenset[str]] = frozenset(
    {RUNTIME_ENV_MODEL, RUNTIME_ENV_LAUNCH_CONFIG, _ENV_API_KEY, _ENV_AUTH_TOKEN, _ENV_BASE_URL}
)


@dataclass(frozen=True)
class LaunchOptionsConfig:
    """Backend-neutral SDK launch knobs resolved from an Agent's config.

    Carried into the container's env (JSON) and rebuilt Runner-side into a
    :class:`RuntimeLaunchRequest`. ``None`` means "the runtime keeps its default":
    an empty tool list becomes ``None`` so an unconfigured agent still gets the
    platform's full Claude Code tool set rather than zero tools.

    ``allowed_tools`` is a historical field name: it carries the *model-visible*
    tool set the editor chose (mapped to the SDK ``tools`` option), NOT the SDK's
    auto-approve subset. ``auto_approved_tools`` is that subset. ``None`` keeps
    the derived default (every launched tool except the dangerous set). An
    explicit list is the user's choice for the visible tools; hidden non-dangerous
    tools stay auto-approved. ``permission_mode`` is the initial permission mode
    the container launches with, including ``dontAsk`` for unattended agents.
    """

    system_prompt_append: str | None = None
    allowed_tools: list[str] | None = None
    auto_approved_tools: list[str] | None = None
    max_turns: int | None = None
    effort: str | None = None
    permission_mode: LaunchPermissionMode | None = None


def build_runtime_env(*, config: AgentSoulConfig) -> dict[str, str]:
    """Build the container env increment for one Agent's run.

    Auth is mutually exclusive: an ``auth_token`` (compatible gateway, bearer) is
    written as ``ANTHROPIC_AUTH_TOKEN``, otherwise ``api_key`` (official Anthropic)
    as ``ANTHROPIC_API_KEY``. Only one is ever emitted, so a node-level fallback of
    the *other* kind cannot linger beside it once this increment is layered on
    (the runtime layer clears the counterpart — see docker_app_runtime).

    Order matters: declared ``env.variables`` are laid down first, then the
    platform-owned credential/model/launch vars overwrite them, so a tenant
    variable can never shadow the key/url/model or the resolved launch knobs
    (决策 3-管道 / 3a).
    """
    env: dict[str, str] = {}

    for variable in config.env.variables:
        name = _env_variable_name(variable)
        if name is None or name in _RESERVED_ENV_NAMES:
            continue
        value = _env_variable_value(variable)
        if value is None:
            continue
        env[name] = value

    model_config = config.model
    if model_config is not None and model_config.model:
        env[RUNTIME_ENV_MODEL] = model_config.model
    launch = build_launch_options_config(config)
    env[RUNTIME_ENV_LAUNCH_CONFIG] = json.dumps(dataclasses.asdict(launch))
    return env


def attach_dify_tool_descriptors(
    runtime_env: dict[str, str], descriptors: list[dict[str, object]]
) -> dict[str, str]:
    """Bolt resolved Dify tool descriptors into the launch-config JSON blob.

    ``build_runtime_env`` intentionally leaves ``dify_tools`` out of the launch
    knobs — resolving descriptors needs the DB (``get_agent_tool_runtime``), and
    :func:`build_launch_options_config` must stay side-effect free. The provisioning
    path resolves descriptors separately, then calls this pure serializer to merge
    them into the same ``AGENT_RUNNER_LAUNCH_CONFIG`` JSON field alongside the launch
    knobs. Descriptors must already be plain dicts (``dataclasses.asdict`` upstream),
    so this module never depends on the tool bridge.
    """
    if not descriptors:
        return runtime_env
    launch = json.loads(runtime_env[RUNTIME_ENV_LAUNCH_CONFIG])
    launch["dify_tools"] = descriptors
    runtime_env[RUNTIME_ENV_LAUNCH_CONFIG] = json.dumps(launch)
    return runtime_env


def attach_knowledge_runtime(
    runtime_env: dict[str, str],
    *,
    knowledge_tools: list[dict[str, object]],
    eager_knowledge_queries: list[dict[str, object]],
) -> dict[str, str]:
    """Bolt resolved knowledge runtime payloads into the launch-config JSON blob.

    Mirrors :func:`attach_dify_tool_descriptors`: the pure mapping (and its split)
    lives in the knowledge bridge, and the provisioning path calls this serializer to
    merge the two plain-dict lists into ``AGENT_RUNNER_LAUNCH_CONFIG`` under their own
    ``knowledge_tools`` / ``eager_knowledge_queries`` keys. Both are emitted only when
    non-empty so an unconfigured agent carries no knowledge fields at all.
    """
    if not knowledge_tools and not eager_knowledge_queries:
        return runtime_env
    launch = json.loads(runtime_env[RUNTIME_ENV_LAUNCH_CONFIG])
    if knowledge_tools:
        launch["knowledge_tools"] = knowledge_tools
    if eager_knowledge_queries:
        launch["eager_knowledge_queries"] = eager_knowledge_queries
    runtime_env[RUNTIME_ENV_LAUNCH_CONFIG] = json.dumps(launch)
    return runtime_env


def build_launch_options_config(config: AgentSoulConfig) -> LaunchOptionsConfig:
    """Resolve the append-style system prompt, tool whitelist, and SDK caps."""
    system_prompt = config.prompt.system_prompt.strip()
    sdk_config = config.sdk
    explicit_auto_approved = sdk_config.auto_approved_tools
    return LaunchOptionsConfig(
        system_prompt_append=system_prompt or None,
        allowed_tools=list(sdk_config.allowed_tools) or None,
        auto_approved_tools=list(explicit_auto_approved) if explicit_auto_approved is not None else None,
        max_turns=sdk_config.max_turns,
        effort=sdk_config.effort,
        permission_mode=sdk_config.permission_mode or None,
    )


def _env_variable_name(variable: object) -> str | None:
    """Pick the env var name from the flexible name fields, in priority order."""
    for attr in ("env_name", "name", "key", "variable"):
        candidate = getattr(variable, attr, None)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
    return None


def _env_variable_value(variable: object) -> str | None:
    """Resolve the value (falling back to default); stringify for the shell env."""
    value = getattr(variable, "value", None)
    if value is None:
        value = getattr(variable, "default", None)
    if value is None:
        return None
    return value if isinstance(value, str) else str(value)
