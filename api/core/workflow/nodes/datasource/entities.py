from pydantic import BaseModel


class DatasourceNodeData(BaseModel):
    """Stub for removed datasource node; retains only the fields consumed by
    ``RagPipelineDslService._extract_dependencies_from_workflow_graph``.
    """

    provider_type: str = ""
    plugin_id: str = ""
