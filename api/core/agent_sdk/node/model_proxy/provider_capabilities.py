"""Pure provider capability policy shared by config and runtime boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CredentialScope(StrEnum):
    PROVIDER = "provider"
    MODEL = "model"


@dataclass(frozen=True, slots=True)
class ProviderCapability:
    canonical_name: str
    aliases: frozenset[str]


def _capability(canonical_name: str, *short_aliases: str) -> ProviderCapability:
    return ProviderCapability(
        canonical_name=canonical_name,
        aliases=frozenset({canonical_name, *short_aliases}),
    )


# Aihubmix is the only provider sent through LiteLLM. Its short alias is accepted at save time.
# Other providers must already be a canonical provider id and are rejected by the model proxy.
BUILTIN_AIHUBMIX_PROVIDER = "langgenius/aihubmix/aihubmix"

BUILTIN_PROVIDER_CAPABILITIES = (_capability(BUILTIN_AIHUBMIX_PROVIDER, "aihubmix"),)

_PROVIDER_CAPABILITY_BY_ALIAS = {
    alias: capability for capability in BUILTIN_PROVIDER_CAPABILITIES for alias in capability.aliases
}


def provider_capability(provider: str) -> ProviderCapability | None:
    """Return built-in identity metadata, not platform Provider support status."""
    return _PROVIDER_CAPABILITY_BY_ALIAS.get(provider.strip())


def uses_litellm(provider: str) -> bool:
    """Aihubmix is the only provider whose credentials are sent through LiteLLM."""
    return provider_capability(provider) is not None


def canonical_provider(provider: str) -> str:
    """Canonicalize built-in aliases while preserving dynamic canonical IDs."""
    normalized = provider.strip()
    capability = provider_capability(normalized)
    return capability.canonical_name if capability is not None else normalized


def canonical_plugin_id(provider: str) -> str:
    """Return the plugin ID owned by a canonical model-provider ID."""
    parts = canonical_provider(provider).split("/")
    if len(parts) != 3 or not all(parts):
        raise ValueError("model_provider must be a canonical provider ID")
    return "/".join(parts[:2])
