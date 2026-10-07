"""dify_tool_bridge — resolve Dify tools into SDK-ready descriptors (provider-agnostic).

This is the bridge's data layer. It turns the persisted ``AgentSoulDifyToolConfig``
selection into a list of :class:`DifyToolDescriptor` — the pure, transport-safe
shape the container wraps into ``@tool`` handlers. It is SD-K agnostic: it imports
nothing from ``claude_agent_sdk`` and produces no SDK objects, only plain
descriptors, so it can run in the Node/provisioning process where the DB and
tenant-bound credentials actually live.

The import constraint ("``claude_agent_sdk_runtime`` is the only module allowed to
``import claude_agent_sdk``") stays intact by design here.

Two jobs:

1. :func:`resolve_dify_tool_descriptors` — for each configured Dify tool entry,
   resolve its model-visible JSON schema + description via
   ``ToolManager.get_agent_tool_runtime`` (which already handles credential
   decryption and provider dispatch for all four active provider types), then
   collapse it into a descriptor. A ``tool_name=None`` entry expands to every tool
   the provider currently declares.
2. :class:`DifyToolDescriptor` — the descriptor itself. It carries the tool's
   ``name`` / ``description`` / ``json_schema`` (for the ``@tool`` ``input_schema``)
   plus the minimal identity needed to *execute* the tool later (provider type /
   id / tool name / credential id reference). It carries **no secret**: the
   ``credential_ref_id`` is only an id, and credentials are re-decrypted in the
   Node execution endpoint, not here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from core.tools.entities.agent_tool_entity import AgentToolEntity
from core.tools.entities.tool_entities import ToolProviderType
from core.tools.tool_manager import ToolManager
from models.agent_config_entities import AgentSoulDifyToolConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DifyToolDescriptor:
    """A pure descriptor for one Dify tool, ready to be wrapped as an SDK tool.

    ``name`` is the bare tool-name component; the SDK-facing name is assembled by
    the caller as ``mcp__dify_tools__{name}``. ``json_schema`` is the result of
    ``tool.get_llm_parameters_json_schema()`` (LLM-visible parameters only).
    ``credential_ref_id`` is the credential id reference — never a decrypted
    secret; execution resolves the credential fresh in the Node endpoint.
    """

    name: str
    description: str
    json_schema: dict[str, Any]
    provider_type: ToolProviderType
    provider_id: str
    tool_name: str
    credential_ref_id: str | None

    @classmethod
    def from_tool(
        cls,
        *,
        tool_name: str,
        description: str,
        json_schema: dict[str, Any],
        provider_type: ToolProviderType,
        provider_id: str,
        credential_ref_id: str | None,
    ) -> DifyToolDescriptor:
        return cls(
            name=tool_name,
            description=description,
            json_schema=json_schema,
            provider_type=provider_type,
            provider_id=provider_id,
            tool_name=tool_name,
            credential_ref_id=credential_ref_id,
        )


def _tool_description(tool: Any) -> str:
    """Best-effort LLM-facing description for a resolved Tool runtime."""
    description = getattr(tool.entity, "description", None)
    if description is None:
        return ""
    llm = getattr(description, "llm", None)
    if isinstance(llm, str) and llm.strip():
        return llm.strip()
    # Fall back to the human-facing text when an LLM description is absent.
    human = getattr(description, "human", None)
    if isinstance(human, str) and human.strip():
        return human.strip()
    return ""


def resolve_dify_tool_descriptors(
    *,
    tenant_id: str,
    app_id: str,
    dify_tools: list[AgentSoulDifyToolConfig],
) -> list[DifyToolDescriptor]:
    """Resolve every configured Dify tool entry into a descriptor list.

    A ``tool_name=None`` entry means "all tools currently declared by this
    provider"; it is expanded by asking ``get_agent_tool_runtime`` with each tool
    name the provider lists. A provider that cannot be found, or an entry whose
    credential is missing, is skipped with a warning (never raises — a partial
    failure degrades the bridge, not the whole App instance).
    """
    descriptors: list[DifyToolDescriptor] = []
    for entry in dify_tools:
        if not entry.enabled:
            continue
        tool_names = _entry_tool_names(tenant_id, entry)
        for tool_name in tool_names:
            descriptor = _resolve_one(
                tenant_id=tenant_id,
                app_id=app_id,
                entry=entry,
                tool_name=tool_name,
            )
            if descriptor is not None:
                descriptors.append(descriptor)
    return descriptors


def _entry_tool_names(tenant_id: str, entry: AgentSoulDifyToolConfig) -> list[str]:
    """Return the tool names an entry selects; ``None`` expands the provider's set."""
    if entry.tool_name:
        return [entry.tool_name]

    provider_id = entry.provider_id or entry.provider
    if not provider_id:
        return []

    try:
        tools: list[Any]
        match entry.provider_type:
            case ToolProviderType.BUILT_IN:
                controller = ToolManager.get_builtin_provider(provider_id, tenant_id)
                tools = list(controller.get_tools())
            case ToolProviderType.API:
                controller, _ = ToolManager.get_api_provider_controller(tenant_id, provider_id)
                tools = list(controller.get_tools(tenant_id))
            case ToolProviderType.PLUGIN:
                controller = ToolManager.get_plugin_provider(provider_id, tenant_id)
                tools = list(controller.get_tools())
            case ToolProviderType.MCP:
                controller = ToolManager.get_mcp_provider_controller(tenant_id, provider_id)
                tools = list(controller.get_tools())
            case _:
                raise ValueError(f"unsupported provider type for enumeration: {entry.provider_type}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("dify_tool_bridge: provider %s tools enumerate failed: %s", provider_id, exc)
        return []

    names: list[str] = []
    for tool in tools:
        entity = getattr(tool, "entity", None)
        identity = getattr(entity, "identity", None)
        if identity is not None and identity.name:
            names.append(identity.name)
    return names


def _resolve_one(
    *,
    tenant_id: str,
    app_id: str,
    entry: AgentSoulDifyToolConfig,
    tool_name: str,
) -> DifyToolDescriptor | None:
    provider_id = entry.provider_id or entry.provider or ""
    credential_ref_id = entry.credential_ref.id if entry.credential_ref else None

    entity = AgentToolEntity(
        provider_type=entry.provider_type,
        provider_id=provider_id,
        tool_name=tool_name,
        credential_id=credential_ref_id,
    )
    try:
        tool = ToolManager.get_agent_tool_runtime(
            tenant_id=tenant_id,
            app_id=app_id,
            agent_tool=entity,
            user_id=None,
        )
    except Exception as exc:  # noqa: BLE001 — per-tool failure degrades, not raises
        logger.warning(
            "dify_tool_bridge: skip tool %s/%s (%s): %s",
            provider_id,
            tool_name,
            entry.provider_type,
            exc,
        )
        return None

    description = entry.description or _tool_description(tool)
    try:
        json_schema = tool.get_llm_parameters_json_schema()
    except Exception as exc:  # noqa: BLE001
        logger.warning("dify_tool_bridge: schema for %s failed: %s", tool_name, exc)
        json_schema = {"type": "object", "properties": {}, "required": []}

    return DifyToolDescriptor.from_tool(
        tool_name=tool_name,
        description=description,
        json_schema=json_schema,
        provider_type=entry.provider_type,
        provider_id=provider_id,
        credential_ref_id=credential_ref_id,
    )