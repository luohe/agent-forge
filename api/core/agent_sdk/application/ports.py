"""Application ports — the aggregation surface for outward-facing seams.

Ports are the interfaces the application layer owns and that outer adapters
implement (dependency inversion). The runtime-backend port ``AppRuntime`` is
defined in its own ``app_runtime.py`` module and re-exported here so downstream
tasks have one stable ``core.agent_sdk.application.ports`` import surface as more
ports are added.

Hard boundary (Global Constraint G): this module MUST NOT import
``claude_agent_sdk`` or ``docker``.
"""

from __future__ import annotations

from core.agent_sdk.application.app_runtime import AppRuntime

__all__ = ["AppRuntime"]
