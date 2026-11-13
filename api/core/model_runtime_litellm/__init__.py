"""LiteLLM-backed model runtime for the standalone model-config library (agent-model-config ADR-5).

`ModelManager.get_model_instance → ModelInstance.invoke_*` is the consumption
contract; this package supplies the graphon runtime behind it when the target
model comes from `model_configs` instead of the legacy plugin provider tables.
"""

import os

# LiteLLM tries to fetch the remote model cost map on import; on the office
# network that request fails (Errno 99) and only logs a WARNING before falling
# back to the bundled backup. Use the local maps up front — same as the node
# model proxy (core.agent_sdk.node.model_proxy).
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "true"
os.environ["LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS"] = "true"
