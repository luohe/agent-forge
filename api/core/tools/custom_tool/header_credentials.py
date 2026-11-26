from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.entities.provider_entities import ProviderConfig, ProviderConfigType
from core.tools.__base.tool_provider import ToolProviderController
from core.tools.entities.common_entities import I18nObject

HEADER_SECRET_PREFIX = "header::"
_LEGACY_HEADER_FIELDS = {"api_key_header", "api_key_value", "api_key_header_prefix"}
_HEADER_ONLY_FIELDS = {"api_key_header", "api_key_header_prefix"}
_HEADER_AUTH_TYPES = {"api_key_header", "api_key"}


def header_secret_key(name: str) -> str:
    return f"{HEADER_SECRET_PREFIX}{name}"


def is_header_secret_key(key: object) -> bool:
    return isinstance(key, str) and key.startswith(HEADER_SECRET_PREFIX)


def header_name_from_secret_key(key: str) -> str:
    return key.removeprefix(HEADER_SECRET_PREFIX)


def mask_secret(value: str) -> str:
    if len(value) > 6:
        return value[:2] + "*" * (len(value) - 4) + value[-2:]
    return "*" * len(value)


def apply_legacy_prefix(value: str, prefix: object) -> str:
    if prefix == "basic" and value:
        return f"Basic {value}"
    if prefix == "bearer" and value:
        return f"Bearer {value}"
    return value


def credential_schema_names(controller: ToolProviderController) -> set[str]:
    names: set[str] = set()
    for item in controller.entity.credentials_schema:
        name = getattr(item, "name", None)
        if isinstance(name, str):
            names.add(name)
    return names


def bind_header_secret_schema(controller: ToolProviderController, credentials: Mapping[str, Any]) -> None:
    """Register header::{name} values so the credential encrypter treats them as secrets."""
    existing = credential_schema_names(controller)
    for key in credentials:
        if not is_header_secret_key(key) or key in existing:
            continue
        controller.entity.credentials_schema.append(
            ProviderConfig(
                name=key,
                required=False,
                type=ProviderConfigType.SECRET_INPUT,
                help=I18nObject(en_US="HTTP header value", zh_Hans="HTTP 请求头的值"),
            )
        )
        existing.add(key)


def relax_single_header_secret(controller: ToolProviderController, credentials: Mapping[str, Any]) -> None:
    """Header auth can be satisfied by header::{name} secrets instead of api_key_value."""
    if not any(is_header_secret_key(key) for key in credentials):
        return
    for item in controller.entity.credentials_schema:
        if item.name == "api_key_value":
            item.required = False


def present_api_credentials(credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Collapse stored header secrets into the headers map the auth panel edits."""
    presented = dict(credentials)
    headers: dict[str, str] = {}
    for key in list(presented):
        if not is_header_secret_key(key):
            continue
        name = header_name_from_secret_key(key)
        value = presented.pop(key)
        if name and isinstance(value, str):
            headers[name] = value
    if headers:
        presented["headers"] = headers
    elif presented.get("auth_type") in _HEADER_AUTH_TYPES and isinstance(presented.get("api_key_value"), str):
        if presented["api_key_value"]:
            name = presented.get("api_key_header") or "Authorization"
            if isinstance(name, str) and name:
                presented["headers"] = {name: presented["api_key_value"]}
    return presented


def attach_runtime_headers(credentials: Mapping[str, Any]) -> dict[str, Any]:
    """Add the headers map a request should send. Legacy Basic/Bearer applies only to the single-header form."""
    result = dict(credentials)
    headers: dict[str, str] = {}
    for key, value in result.items():
        if not is_header_secret_key(key) or not isinstance(value, str) or not value:
            continue
        name = header_name_from_secret_key(key)
        if name:
            headers[name] = value
    if not headers and result.get("auth_type") in _HEADER_AUTH_TYPES:
        value = result.get("api_key_value")
        name = result.get("api_key_header") or "Authorization"
        if isinstance(value, str) and value and isinstance(name, str) and name:
            headers[name] = apply_legacy_prefix(value, result.get("api_key_header_prefix"))
    if headers:
        result["headers"] = headers
    return result


def prepare_api_credentials_for_storage(
    incoming: Mapping[str, Any],
    original: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Flatten credentials.headers into encrypted header::{name} fields.

    An unchanged masked value is replaced with the stored secret. Migrating the legacy
    single header also reapplies its Basic/Bearer prefix to that restored value.
    """
    auth_type = incoming.get("auth_type")
    if auth_type == "none":
        return {"auth_type": "none"}
    if auth_type == "api_key_query":
        return _with_restored_api_key_value(
            {
                key: value
                for key, value in incoming.items()
                if key != "headers" and key not in _HEADER_ONLY_FIELDS and not is_header_secret_key(key)
            },
            original,
        )

    headers = incoming.get("headers")
    if not isinstance(headers, dict):
        return _with_restored_api_key_value(
            {key: value for key, value in incoming.items() if key != "headers"},
            original,
        )

    pool = _claimable_secrets(original or {})
    used: set[int] = set()
    resolved: dict[str, str] = {}
    pending: list[tuple[str, str]] = []
    for raw_name, raw_value in headers.items():
        name, value = _validate_header(raw_name, raw_value)
        if _header_name_taken(name, resolved, pending):
            raise ValueError(f"duplicate header {name}")
        same_name = _claim_same_name(pool, used, name, value)
        if same_name is None:
            pending.append((name, value))
        else:
            resolved[name] = same_name
    for name, value in pending:
        restored = _claim_unique_mask(pool, used, value)
        resolved[name] = value if restored is None else restored

    if auth_type in _HEADER_AUTH_TYPES and not resolved:
        raise ValueError("at least one header is required")

    result = {
        key: value
        for key, value in incoming.items()
        if key != "headers" and key not in _LEGACY_HEADER_FIELDS and not is_header_secret_key(key)
    }
    for name, value in resolved.items():
        result[header_secret_key(name)] = value
    return result


def _stored_header_values(credentials: Mapping[str, Any]) -> dict[str, str]:
    headers: dict[str, str] = {}
    for key, value in credentials.items():
        if not is_header_secret_key(key) or not isinstance(value, str):
            continue
        name = header_name_from_secret_key(key)
        if name:
            headers[name] = value
    return headers


def _with_restored_api_key_value(credentials: dict[str, Any], original: Mapping[str, Any] | None) -> dict[str, Any]:
    """Put the stored query or legacy header secret back when the form resubmits its mask."""
    if original is None:
        return credentials
    incoming_value = credentials.get("api_key_value")
    stored_value = original.get("api_key_value")
    if (
        isinstance(incoming_value, str)
        and isinstance(stored_value, str)
        and stored_value
        and incoming_value == mask_secret(stored_value)
    ):
        credentials["api_key_value"] = stored_value
    return credentials


def _claimable_secrets(original: Mapping[str, Any]) -> list[tuple[str, str, str]]:
    """Secrets a submitted header can reclaim: (name, mask shown in the form, plaintext to store)."""
    secrets = [(name, mask_secret(plain), plain) for name, plain in _stored_header_values(original).items()]
    legacy_name, legacy_plain, legacy_masked = _legacy_header(original)
    if legacy_name and legacy_plain is not None and legacy_masked is not None:
        secrets.append((legacy_name, legacy_masked, legacy_plain))
    return secrets


def _claim_same_name(pool: list[tuple[str, str, str]], used: set[int], name: str, value: str) -> str | None:
    for index, (secret_name, masked, plain) in enumerate(pool):
        if index not in used and secret_name == name and value == masked:
            used.add(index)
            return plain
    return None


def _claim_unique_mask(pool: list[tuple[str, str, str]], used: set[int], value: str) -> str | None:
    matches = [index for index, (_, masked, _) in enumerate(pool) if index not in used and masked == value]
    if len(matches) != 1:
        return None
    used.add(matches[0])
    return pool[matches[0]][2]


def _legacy_header(credentials: Mapping[str, Any]) -> tuple[str | None, str | None, str | None]:
    if any(is_header_secret_key(key) for key in credentials):
        return None, None, None
    value = credentials.get("api_key_value")
    if not isinstance(value, str) or not value:
        return None, None, None
    name = credentials.get("api_key_header") or "Authorization"
    if not isinstance(name, str) or not name:
        return None, None, None
    return name, apply_legacy_prefix(value, credentials.get("api_key_header_prefix")), mask_secret(value)


def _header_name_taken(name: str, resolved: Mapping[str, str], pending: list[tuple[str, str]]) -> bool:
    identity = name.casefold()
    return any(existing.casefold() == identity for existing in resolved) or any(
        pending_name.casefold() == identity for pending_name, _ in pending
    )


def _validate_header(raw_name: object, raw_value: object) -> tuple[str, str]:
    if not isinstance(raw_name, str) or not raw_name.strip():
        raise ValueError("header name is required")
    name = raw_name.strip()
    if not isinstance(raw_value, str) or raw_value == "":
        raise ValueError(f"header {name} value is required")
    if any(char in name or char in raw_value for char in ("\r", "\n", "\x00")):
        raise ValueError(f"header {name} contains invalid characters")
    return name, raw_value
