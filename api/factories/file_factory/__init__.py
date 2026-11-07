"""Workflow file factory package.

This package normalizes workflow-layer file payloads into graph-layer ``File``
values. It keeps tenancy and ownership checks in the application layer and
exports the workflow-facing file builders for callers.
"""

from .builders import build_from_mapping, build_from_mappings
from .storage_keys import StorageKeyLoader

__all__ = [
    "StorageKeyLoader",
    "build_from_mapping",
    "build_from_mappings",
]
