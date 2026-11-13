"""独立模型配置库领域层（agent-model-config ADR-1/3/6）。

console 与各消费链路共用同一套实体/加密/能力兜底逻辑；
存储见 api/models/model_config.py，管理与读取见 services/model_config_service.py。
"""

import os

# LiteLLM tries to fetch the remote model cost map on import; on the office
# network that request fails (Errno 99) and only logs a WARNING before falling
# back to the bundled backup. Use the local maps up front — same as the node
# model proxy (core.agent_sdk.node.model_proxy).
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "true"
os.environ["LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS"] = "true"
