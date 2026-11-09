"""Console binding resolver — in-memory cache + lazy-pull from the console (ADR-2).

Replaces the per-request SQL owner-chain JOIN and credential decrypt on the Node:
the console resolves the binding once per ``(instance_id, generation)`` and this
adapter caches it in process memory. The model-request hot path then does zero DB
queries and zero network round-trips; a cache miss performs one authenticated
pull (``GET /console/api/agent-nodes/bindings/{instance_id}``, CONTROL_TOKEN
Bearer). Pull failures are fail-closed — the request is rejected, no fallback to
Provider env.

Tuple-structured as two thin adapters over one cache: ``RuntimeModelResolver``
and ``CredentialRepository`` share the ``resolve`` name in the contracts, so a
single class cannot implement both duties without type-dispatching sleight.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import httpx

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.contracts import (
    ProviderCredential,
    RuntimeModel,
    RuntimePhysicalIdentity,
)
from core.agent_sdk.node.model_proxy.errors import (
    RuntimeModelUnavailableError,
    UnsafeEndpointError,
)
from core.helper.ssrf_proxy import validate_outbound_url
from core.tools.errors import ToolSSRFError

logger = logging.getLogger(__name__)

_CONNECT_TIMEOUT_SECONDS = 5.0
_PULL_TIMEOUT_SECONDS = 30.0
_MAX_CONCURRENT_PULLS = 16


class ConsoleBindingCache:
    """Stores the (instance_id, generation) → (RuntimeModel, ProviderCredential) bindings."""

    def __init__(
        self,
        *,
        control_plane_url: str,
        control_token: str,
        client: httpx.Client | None = None,
    ) -> None:
        if not control_plane_url:
            raise ValueError("AGENT_NODE_CONTROL_PLANE_URL is required for the binding resolver")
        if not control_token:
            raise ValueError("AGENT_NODE_CONTROL_TOKEN is required for the binding resolver")
        self._base_url = control_plane_url.rstrip("/") + "/console/api/agent-nodes/bindings"
        self._headers = {"Authorization": f"Bearer {control_token}"}
        self._client = client or httpx.Client(
            trust_env=False,
            # httpx 要求 default 或四参全显式：default=read，connect 单独收紧。
            timeout=httpx.Timeout(_PULL_TIMEOUT_SECONDS, connect=_CONNECT_TIMEOUT_SECONDS),
            limits=httpx.Limits(
                max_connections=_MAX_CONCURRENT_PULLS * 2,
                max_keepalive_connections=_MAX_CONCURRENT_PULLS,
            ),
        )
        self._semaphore = asyncio.Semaphore(_MAX_CONCURRENT_PULLS)
        self._cache: dict[tuple[str, int], tuple[RuntimeModel, ProviderCredential]] = {}
        # Per-key singleflight: a rebuilt container's first requests must not
        # stampede the console resolve endpoint.
        self._pull_locks: dict[tuple[str, int], asyncio.Lock] = {}

    async def model_for(self, identity: RuntimePhysicalIdentity) -> RuntimeModel:
        key = (identity.instance_id, identity.generation)
        cached = self._cache.get(key)
        if cached is not None:
            return cached[0]
        return (await self._pull(identity))[0]

    async def credential_for(self, runtime: RuntimeModel) -> ProviderCredential:
        cached = self._cache.get((runtime.instance_id, runtime.generation))
        if cached is None:
            raise RuntimeModelUnavailableError("runtime binding is not cached")
        return cached[1]

    async def _pull(self, identity: RuntimePhysicalIdentity) -> tuple[RuntimeModel, ProviderCredential]:
        key = (identity.instance_id, identity.generation)
        lock = self._pull_locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached
            async with self._semaphore:
                binding = await asyncio.to_thread(self._pull_sync, identity)
            # A newer generation of the same instance invalidates every older
            # cached entry; keep the map bounded to the live bindings.
            for stale_key in [k for k in self._cache if k[0] == identity.instance_id]:
                del self._cache[stale_key]
            self._pull_locks.pop(key, None)
            self._cache[key] = binding
            return binding

    def _pull_sync(self, identity: RuntimePhysicalIdentity) -> tuple[RuntimeModel, ProviderCredential]:
        url = f"{self._base_url}/{identity.instance_id}"
        try:
            response = self._client.get(
                url,
                params={
                    "node_id": identity.node_id,
                    "app_id": identity.app_id,
                    "runtime_role": identity.runtime_role.value,
                    "generation": identity.generation,
                },
                headers=self._headers,
            )
        except httpx.HTTPError as error:
            logger.warning("console binding pull unreachable for %s: %s", identity.instance_id, error)
            raise RuntimeModelUnavailableError("control plane unreachable") from error
        if response.status_code == 404:
            raise RuntimeModelUnavailableError("runtime owner chain is not current")
        if response.status_code != 200:
            logger.warning(
                "console binding pull failed for %s: status=%s",
                identity.instance_id,
                response.status_code,
            )
            raise RuntimeModelUnavailableError("control plane binding pull failed")

        binding = _parse_binding(response.json(), identity)
        if binding[1].api_base is not None:
            try:
                validate_outbound_url(binding[1].api_base)
            except ToolSSRFError as error:
                raise UnsafeEndpointError("custom model endpoint is unsafe") from error
        return binding


class ConsoleRuntimeModelResolver:
    """``RuntimeModelResolver`` facade over the shared binding cache."""

    def __init__(self, cache: ConsoleBindingCache) -> None:
        self._cache = cache

    async def resolve(self, identity: RuntimePhysicalIdentity) -> RuntimeModel:
        return await self._cache.model_for(identity)


class ConsoleCredentialRepository:
    """``CredentialRepository`` facade over the shared binding cache."""

    def __init__(self, cache: ConsoleBindingCache) -> None:
        self._cache = cache

    async def resolve(self, runtime: RuntimeModel) -> ProviderCredential:
        return await self._cache.credential_for(runtime)


def _parse_binding(payload: Any, identity: RuntimePhysicalIdentity) -> tuple[RuntimeModel, ProviderCredential]:
    """Validate the console binding, re-checking it against the physical identity."""
    if not isinstance(payload, dict):
        raise RuntimeModelUnavailableError("control plane returned an invalid binding")
    credential = _parse_credential(payload.get("credential"))
    runtime = _parse_model(payload)
    if runtime.instance_id != identity.instance_id or runtime.generation != identity.generation:
        raise RuntimeModelUnavailableError("binding identity echo mismatch")
    if runtime.app_id != identity.app_id or runtime.runtime_role is not identity.runtime_role:
        raise RuntimeModelUnavailableError("binding identity echo mismatch")
    return runtime, credential


def _parse_credential(raw: Any) -> ProviderCredential:
    if not isinstance(raw, dict):
        raise RuntimeModelUnavailableError("control plane returned an invalid credential")
    api_key = raw.get("api_key")
    litellm_provider = raw.get("litellm_provider")
    api_base = raw.get("api_base")
    if api_key is not None and not isinstance(api_key, str):
        raise RuntimeModelUnavailableError("control plane returned an invalid credential")
    if not isinstance(litellm_provider, str) or not litellm_provider:
        raise RuntimeModelUnavailableError("control plane returned an invalid credential")
    if api_base is not None and not isinstance(api_base, str):
        raise RuntimeModelUnavailableError("control plane returned an invalid credential")
    raw_headers = raw.get("extra_headers")
    extra_headers: dict[str, str] | None = None
    if raw_headers is not None:
        if not isinstance(raw_headers, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in raw_headers.items()
        ):
            raise RuntimeModelUnavailableError("control plane returned an invalid credential")
        extra_headers = dict(raw_headers)
    return ProviderCredential(
        api_key=api_key, litellm_provider=litellm_provider, api_base=api_base, extra_headers=extra_headers
    )


def _parse_model(payload: dict[str, Any]) -> RuntimeModel:
    try:
        runtime_role = RuntimeRole(payload["runtime_role"])
        generation = int(payload["generation"])
    except (KeyError, TypeError, ValueError):
        raise RuntimeModelUnavailableError("control plane returned an invalid binding") from None
    fields: dict[str, Any] = {}
    for name in (
        "tenant_id",
        "app_id",
        "agent_id",
        "instance_id",
        "snapshot_id",
        "snapshot_fingerprint",
        "provider",
        "model",
        "credential_type",
        "credential_ref",
    ):
        value = payload.get(name)
        if not isinstance(value, str) or not value:
            raise RuntimeModelUnavailableError(f"binding field {name!r} is missing")
        fields[name] = value
    return RuntimeModel(
        tenant_id=fields["tenant_id"],
        app_id=fields["app_id"],
        agent_id=fields["agent_id"],
        runtime_role=runtime_role,
        instance_id=fields["instance_id"],
        generation=generation,
        snapshot_id=fields["snapshot_id"],
        snapshot_fingerprint=fields["snapshot_fingerprint"],
        provider=fields["provider"],
        model=fields["model"],
        credential_type=fields["credential_type"],
        credential_ref=fields["credential_ref"],
    )
