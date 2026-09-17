"""Server-side configuration for Agent Model Gateway authentication."""

from urllib.parse import urlsplit

from pydantic import Field, PositiveFloat, PositiveInt, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings


class AgentModelGatewayConfig(BaseSettings):
    """Configure the trusted gateway endpoint and its dedicated signing key."""

    AGENT_MODEL_GATEWAY_ENABLED: bool = Field(default=False, description="Enable Agent Model Gateway integration.")
    AGENT_MODEL_GATEWAY_BASE_URL: str | None = Field(default=None, description="Agent Model Gateway base URL.")
    AGENT_MODEL_GATEWAY_SIGNING_KEY: SecretStr | None = Field(
        default=None,
        min_length=32,
        description="Dedicated key for signing scoped Agent Model Gateway runtime tokens.",
    )
    AGENT_MODEL_GATEWAY_SIGNING_KID: str = Field(default="gateway-v1", min_length=1, max_length=255)
    AGENT_MODEL_GATEWAY_ISSUER: str = Field(default="agentforge-control-plane", min_length=1, max_length=512)
    AGENT_MODEL_GATEWAY_AUDIENCE: str = Field(default="agentforge-model-gateway", min_length=1, max_length=512)
    AGENT_MODEL_GATEWAY_TOKEN_TTL_SECONDS: PositiveInt = Field(default=300, le=86_400)
    AGENT_MODEL_GATEWAY_BIND_HOST: str = Field(default="0.0.0.0", min_length=1, max_length=255)
    AGENT_MODEL_GATEWAY_BIND_PORT: PositiveInt = Field(default=8200, le=65_535)
    AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_URL: str | None = Field(default=None)
    AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_TOKEN: SecretStr | None = Field(default=None)
    AGENT_MODEL_GATEWAY_LOGICAL_MODEL_ID: str | None = Field(default=None, max_length=255)
    AGENT_MODEL_GATEWAY_LITELLM_MODEL_ALIAS: str | None = Field(default=None, max_length=255)
    AGENT_MODEL_GATEWAY_REQUEST_BODY_LIMIT_BYTES: PositiveInt = Field(default=10 * 1024 * 1024)
    AGENT_MODEL_GATEWAY_CONNECT_TIMEOUT_SECONDS: PositiveFloat = Field(default=30.0)
    AGENT_MODEL_GATEWAY_BODY_TIMEOUT_SECONDS: PositiveFloat = Field(default=30.0)
    AGENT_MODEL_GATEWAY_STREAM_TIMEOUT_SECONDS: PositiveFloat = Field(default=1200.0)

    @field_validator(
        "AGENT_MODEL_GATEWAY_SIGNING_KID",
        "AGENT_MODEL_GATEWAY_ISSUER",
        "AGENT_MODEL_GATEWAY_AUDIENCE",
        "AGENT_MODEL_GATEWAY_BIND_HOST",
        mode="before",
    )
    @classmethod
    def normalize_agent_model_gateway_required_string(cls, value: object) -> object:
        """Trim required labels so whitespace-only values fail field constraints."""
        return value.strip() if isinstance(value, str) else value

    @field_validator(
        "AGENT_MODEL_GATEWAY_BASE_URL",
        "AGENT_MODEL_GATEWAY_SIGNING_KEY",
        "AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_URL",
        "AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_TOKEN",
        "AGENT_MODEL_GATEWAY_LOGICAL_MODEL_ID",
        "AGENT_MODEL_GATEWAY_LITELLM_MODEL_ALIAS",
        mode="before",
    )
    @classmethod
    def normalize_agent_model_gateway_optional_string(cls, value: object) -> object:
        """Trim optional strings while preserving secret handling."""
        if isinstance(value, SecretStr):
            normalized = value.get_secret_value().strip()
            return SecretStr(normalized) if normalized else None
        if isinstance(value, str):
            normalized = value.strip()
            return normalized or None
        return value

    @field_validator("AGENT_MODEL_GATEWAY_BASE_URL", "AGENT_MODEL_GATEWAY_LITELLM_INFERENCE_URL")
    @classmethod
    def validate_base_url(cls, value: str | None) -> str | None:
        """Accept only absolute HTTP(S) URLs without embedded request data."""
        if value is None:
            return None
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("gateway URL must be an absolute HTTP(S) URL")
        try:
            _ = parsed.port
        except ValueError as exc:
            raise ValueError("gateway URL must include a valid port") from exc
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("gateway URL must not include credentials, query, or fragment")
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_enabled_control_plane_connection(self) -> "AgentModelGatewayConfig":
        """Only control-plane clients require the public endpoint and signing key."""
        if self.AGENT_MODEL_GATEWAY_ENABLED and not (
            self.AGENT_MODEL_GATEWAY_BASE_URL and self.AGENT_MODEL_GATEWAY_SIGNING_KEY
        ):
            raise ValueError("Agent Model Gateway control-plane settings are required when enabled")
        return self
