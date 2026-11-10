"""LiteLLM-backed model runtime for the standalone model-config library (agent-model-config ADR-5).

`ModelManager.get_model_instance → ModelInstance.invoke_*` is the consumption
contract; this package supplies the graphon runtime behind it when the target
model comes from `model_configs` instead of the legacy plugin provider tables.
"""
