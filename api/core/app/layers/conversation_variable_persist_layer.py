"""
Persist conversation-scoped variable updates emitted by the graph engine.

The graph package emits generic variable update events and stays unaware of
conversation identity or storage concerns. This layer lives in the application
core, listens to those generic events, and persists only the `conversation.*`
scope updates that matter to chat applications.

NOTE: This layer depends on workflow system_variables infrastructure that has been removed.
It is retained as a stub for interface compatibility.
"""

import logging
from typing import override

from graphon.graph_engine.layers import GraphEngineLayer
from graphon.graph_events import GraphEngineEvent

logger = logging.getLogger(__name__)


class ConversationVariablePersistenceLayer(GraphEngineLayer):
    def __init__(self, conversation_variable_updater: object) -> None:
        super().__init__()
        self._conversation_variable_updater = conversation_variable_updater

    @override
    def on_graph_start(self) -> None:
        pass

    @override
    def on_event(self, event: GraphEngineEvent) -> None:
        # Workflow engine removed - variable persistence is no longer operational
        pass

    @override
    def on_graph_end(self, error: Exception | None) -> None:
        pass
