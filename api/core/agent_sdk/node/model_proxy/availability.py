"""Check one Aihubmix model through LiteLLM instead of the plugin sandbox."""

from __future__ import annotations

import asyncio

from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.agent_sdk.node.model_proxy.adapters.litellm_messages import LiteLLMMessagesAdapter
from core.agent_sdk.node.model_proxy.adapters.provider_credentials import aihubmix_host, aihubmix_target
from core.agent_sdk.node.model_proxy.adapters.ssrf_litellm import create_ssrf_litellm_handler
from core.agent_sdk.node.model_proxy.contracts import ModelAdapter, ProviderCredential, RuntimeModel
from core.agent_sdk.node.model_proxy.errors import CredentialUnavailableError, ModelProxyError
from core.agent_sdk.node.model_proxy.provider_capabilities import BUILTIN_AIHUBMIX_PROVIDER
from graphon.model_runtime.errors.validate import CredentialsValidateFailedError

_PROBE_PAYLOAD = {"max_tokens": 1, "messages": [{"role": "user", "content": "hi"}], "stream": False}


def validate_litellm_model_credentials(
    *,
    tenant_id: str,
    model: str,
    credentials: dict,
    adapter: ModelAdapter | None = None,
) -> None:
    """Probe the configured endpoint. The plugin sandbox is not called."""
    try:
        asyncio.run(probe_litellm_model(tenant_id=tenant_id, model=model, credentials=credentials, adapter=adapter))
    except ModelProxyError as error:
        raise CredentialsValidateFailedError(error.code) from error


async def probe_litellm_model(
    *,
    tenant_id: str,
    model: str,
    credentials: dict,
    adapter: ModelAdapter | None = None,
) -> None:
    api_key = credentials.get("api_key")
    if not isinstance(api_key, str) or not api_key.strip():
        raise CredentialUnavailableError("api_key is missing")
    litellm_provider, api_base = aihubmix_target(model, aihubmix_host(credentials))
    credential = ProviderCredential(api_key.strip(), litellm_provider, api_base)
    runtime = RuntimeModel(
        tenant_id=tenant_id,
        app_id="credential-check",
        agent_id="credential-check",
        runtime_role=RuntimeRole.PREVIEW,
        instance_id="credential-check",
        generation=0,
        snapshot_id="credential-check",
        snapshot_fingerprint="credential-check",
        provider=BUILTIN_AIHUBMIX_PROVIDER,
        model=model,
        credential_type="model",
        credential_ref="credential-check",
    )
    owns_handler = adapter is None
    handler = create_ssrf_litellm_handler() if owns_handler else None
    if adapter is None:
        adapter = LiteLLMMessagesAdapter(http_handler=handler)
    try:
        response = await adapter.messages(runtime=runtime, credential=credential, payload=dict(_PROBE_PAYLOAD))
        try:
            if response.streaming:
                async for _chunk in response.iter_sse():
                    break
            else:
                await response.json_body()
        finally:
            await response.close()
    finally:
        if handler is not None:
            await handler.close()
