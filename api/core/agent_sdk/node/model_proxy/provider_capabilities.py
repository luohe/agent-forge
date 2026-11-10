"""Pure provider capability policy shared by config and runtime boundaries."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from core.model_config.entities import SUPPORTED_LITELLM_PROVIDERS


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


# 兼容期遗留：Aihubmix 凭据是最后一种走“插件凭据翻译”的 provider（ADR-3 注册表化兼容项）。
# 配置库条目的 provider 已是 litellm 字符串，不再走别名映射，直接进通用白名单。
BUILTIN_AIHUBMIX_PROVIDER = "langgenius/aihubmix/aihubmix"

BUILTIN_PROVIDER_CAPABILITIES = (_capability(BUILTIN_AIHUBMIX_PROVIDER, "aihubmix"),)

_PROVIDER_CAPABILITY_BY_ALIAS = {
    alias: capability for capability in BUILTIN_PROVIDER_CAPABILITIES for alias in capability.aliases
}

# litellm custom_llm_provider 通用白名单（agent-model-config ADR-3）：与 console 侧
# core.model_config.entities.SUPPORTED_LITELLM_PROVIDERS 同一份，此处只读复用。
SUPPORTED_LITELLM_PROVIDER_SET = SUPPORTED_LITELLM_PROVIDERS


def provider_capability(provider: str) -> ProviderCapability | None:
    """Return built-in identity metadata, not platform Provider support status."""
    return _PROVIDER_CAPABILITY_BY_ALIAS.get(provider.strip())


def uses_litellm(provider: str) -> bool:
    """配置库泛型 provider 与 Aihubmix 兼容项都经 LiteLLM 出站。"""
    normalized = provider.strip()
    return normalized in SUPPORTED_LITELLM_PROVIDER_SET or provider_capability(normalized) is not None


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
