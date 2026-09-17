"""Composition root for the isolated Claude-only Agent Model Gateway."""

from __future__ import annotations

from aiohttp import web
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from configs import dify_config
from core.agent_model_gateway.adapters.current_identity import TrustedCurrentIdentityResolver
from core.agent_model_gateway.adapters.litellm_http import LiteLLMHttpAdapter
from core.agent_model_gateway.adapters.token_codec import RuntimeTokenService
from core.agent_model_gateway.http_surface import create_gateway_app


def build_app() -> web.Application:
    """Build a fail-closed gateway from validated server-side configuration."""
    signing_key = dify_config.AGENT_MODEL_GATEWAY_SIGNING_KEY
    inference_url = dify_config.AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_URL
    inference_token = dify_config.AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_TOKEN
    logical_model_id = dify_config.AGENT_MODEL_GATEWAY_LOGICAL_MODEL_ID
    model_alias = dify_config.AGENT_MODEL_GATEWAY_LITELLM_MODEL_ALIAS
    if signing_key is None or inference_url is None or inference_token is None:
        raise SystemExit("Agent Model Gateway process settings are required")
    if logical_model_id is None or model_alias is None:
        raise SystemExit("Agent Model Gateway model mapping is required")

    engine = create_engine(dify_config.SQLALCHEMY_DATABASE_URI, pool_pre_ping=True)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    verifier = RuntimeTokenService(
        signing_keys={dify_config.AGENT_MODEL_GATEWAY_SIGNING_KID: signing_key.get_secret_value().encode()},
        active_kid=dify_config.AGENT_MODEL_GATEWAY_SIGNING_KID,
        issuer=dify_config.AGENT_MODEL_GATEWAY_ISSUER,
        audience=dify_config.AGENT_MODEL_GATEWAY_AUDIENCE,
        access_ttl_seconds=dify_config.AGENT_MODEL_GATEWAY_TOKEN_TTL_SECONDS,
    )
    resolver = TrustedCurrentIdentityResolver(session_factory=sessions, logical_model_id=logical_model_id)
    upstream = LiteLLMHttpAdapter(
        inference_url=inference_url,
        inference_token=inference_token.get_secret_value(),
        connect_timeout_seconds=dify_config.AGENT_MODEL_GATEWAY_CONNECT_TIMEOUT_SECONDS,
        stream_timeout_seconds=dify_config.AGENT_MODEL_GATEWAY_STREAM_TIMEOUT_SECONDS,
    )
    app = create_gateway_app(
        token_verifier=verifier,
        current_identity_resolver=resolver,
        upstream=upstream,
        downstream_model_alias=model_alias,
        request_body_limit_bytes=dify_config.AGENT_MODEL_GATEWAY_REQUEST_BODY_LIMIT_BYTES,
        request_body_timeout_seconds=dify_config.AGENT_MODEL_GATEWAY_BODY_TIMEOUT_SECONDS,
    )

    async def dispose_engine(_app: web.Application) -> None:
        engine.dispose()

    app.on_cleanup.append(dispose_engine)
    return app


def main() -> None:
    web.run_app(
        build_app(),
        host=dify_config.AGENT_MODEL_GATEWAY_BIND_HOST,
        port=dify_config.AGENT_MODEL_GATEWAY_BIND_PORT,
    )


if __name__ == "__main__":
    main()
