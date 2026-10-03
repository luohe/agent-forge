"""Node-local model proxy with container-bound runtime authentication."""

import os

# Must be set before the first `import litellm`. Otherwise LiteLLM fetches
# the model price map at import, and the Anthropic beta-header map on first use.
os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "true"
os.environ["LITELLM_LOCAL_ANTHROPIC_BETA_HEADERS"] = "true"
