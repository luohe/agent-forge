"""Node-local model proxy settings."""

from pydantic import Field, PositiveInt
from pydantic_settings import BaseSettings


class AgentModelProxyConfig(BaseSettings):
    AGENT_NODE_MODEL_PROXY_ENABLED: bool = Field(default=False)
    AGENT_NODE_MODEL_PROXY_BIND_HOST: str | None = Field(default=None)
    AGENT_NODE_MODEL_PROXY_BIND_PORT: PositiveInt = Field(default=8110, le=65_535)
    AGENT_NODE_MODEL_PROXY_NETWORK: str = Field(default="agent-model-proxy")
    AGENT_NODE_MODEL_PROXY_URL: str | None = Field(default=None)
    AGENT_NODE_MODEL_PROXY_LOGICAL_MODEL: str = Field(default="agentforge-model")
    AGENT_NODE_MODEL_PROXY_BODY_LIMIT_BYTES: PositiveInt = Field(default=10 * 1024 * 1024)
    AGENT_NODE_MODEL_PROXY_RESPONSE_LIMIT_BYTES: PositiveInt = Field(default=32 * 1024 * 1024)
    AGENT_NODE_MODEL_PROXY_EVENT_LIMIT_BYTES: PositiveInt = Field(default=1024 * 1024)
    AGENT_NODE_MODEL_PROXY_FIRST_RESPONSE_TIMEOUT_SECONDS: PositiveInt = Field(default=30)
    AGENT_NODE_MODEL_PROXY_STREAM_TIMEOUT_SECONDS: PositiveInt = Field(default=1200)
    AGENT_NODE_MODEL_PROXY_GLOBAL_CONCURRENCY: PositiveInt = Field(default=32)
    AGENT_NODE_MODEL_PROXY_IDENTITY_CONCURRENCY: PositiveInt = Field(default=4)
    AGENT_NODE_MODEL_PROXY_DB_CONCURRENCY: PositiveInt = Field(default=16)
