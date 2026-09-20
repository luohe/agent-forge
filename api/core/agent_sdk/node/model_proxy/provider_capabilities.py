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
    credential_scopes: tuple[CredentialScope, ...]


def _capability(
    canonical_name: str,
    *short_aliases: str,
    credential_scopes: tuple[CredentialScope, ...],
) -> ProviderCapability:
    return ProviderCapability(
        canonical_name=canonical_name,
        aliases=frozenset({canonical_name, *short_aliases}),
        credential_scopes=credential_scopes,
    )


# These constants describe the credential schemas with built-in runtime adapters.
# They are not a save/publish allowlist; platform providers remain dynamically configured.
BUILTIN_ANTHROPIC_PROVIDER = "langgenius/anthropic/anthropic"
BUILTIN_OPENAI_PROVIDER = "langgenius/openai/openai"
BUILTIN_AZURE_OPENAI_PROVIDER = "langgenius/azure_openai/azure_openai"
BUILTIN_GEMINI_PROVIDER = "langgenius/gemini/google"
BUILTIN_DEEPSEEK_PROVIDER = "langgenius/deepseek/deepseek"

_BOTH_CREDENTIAL_SCOPES = (CredentialScope.MODEL, CredentialScope.PROVIDER)
_PROVIDER_CREDENTIAL_SCOPE = (CredentialScope.PROVIDER,)
_MODEL_CREDENTIAL_SCOPE = (CredentialScope.MODEL,)

BUILTIN_PROVIDER_CAPABILITIES = (
    _capability(BUILTIN_ANTHROPIC_PROVIDER, "anthropic", credential_scopes=_BOTH_CREDENTIAL_SCOPES),
    _capability(BUILTIN_OPENAI_PROVIDER, "openai", credential_scopes=_BOTH_CREDENTIAL_SCOPES),
    _capability(BUILTIN_AZURE_OPENAI_PROVIDER, "azure_openai", credential_scopes=_MODEL_CREDENTIAL_SCOPE),
    _capability(BUILTIN_GEMINI_PROVIDER, "google", credential_scopes=_PROVIDER_CREDENTIAL_SCOPE),
    _capability(BUILTIN_DEEPSEEK_PROVIDER, "deepseek", credential_scopes=_PROVIDER_CREDENTIAL_SCOPE),
)

_PROVIDER_CAPABILITY_BY_ALIAS = {
    alias: capability for capability in BUILTIN_PROVIDER_CAPABILITIES for alias in capability.aliases
}


def provider_capability(provider: str) -> ProviderCapability | None:
    """Return built-in adapter metadata, not platform Provider support status."""
    return _PROVIDER_CAPABILITY_BY_ALIAS.get(provider.strip())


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
