from configs.extra.agent_model_gateway_config import AgentModelGatewayConfig
from configs.extra.archive_config import ArchiveStorageConfig
from configs.extra.knowledge_fs_config import KnowledgeFSConfig
from configs.extra.notion_config import NotionConfig
from configs.extra.sentry_config import SentryConfig


class ExtraServiceConfig(
    # place the configs in alphabet order
    AgentModelGatewayConfig,
    ArchiveStorageConfig,
    KnowledgeFSConfig,
    NotionConfig,
    SentryConfig,
):
    pass
