"""插件目录提取 — README / icon / 工具·事件明细。

README.md 与 icon 是包内文件、不在 manifest.yaml 主字段里，存包时提取落 storage。
工具/事件明细来自包内 provider/tools yaml（manifest ``plugins.tools`` / ``plugins.triggers``
声明的路径），聚合成 capabilities JSON（后端 TRD 阶段 1）。
"""

import io
import zipfile
from typing import Any

import yaml

from core.plugin.entities.plugin import PluginCategory


def extract_readme(pkg: bytes) -> str | None:
    """读包内 README.md（markdown 原文），无则返回 None。"""
    with zipfile.ZipFile(io.BytesIO(pkg)) as zf:
        for name in ("README.md", "readme.md", "README.MD"):
            try:
                return zf.read(name).decode("utf-8", errors="replace")
            except KeyError:
                continue
    return None


def extract_icon(pkg: bytes, icon_filename: str | None = None) -> bytes | None:
    """读包内图标。

    upload_pkg 返回的 manifest.icon 是 daemon 改写后的哈希文件名，zip 里没有这个名字。
    优先用包内 manifest.yaml 的原始 icon（通常是 ``icon.svg``，文件在 ``_assets/`` 下）。
    """
    with zipfile.ZipFile(io.BytesIO(pkg)) as zf:
        names = set(zf.namelist())
        for filename in (_manifest_icon_name(zf), icon_filename):
            if not filename:
                continue
            for candidate in _icon_candidates(filename):
                if candidate in names:
                    return zf.read(candidate)
    return None


def _manifest_icon_name(zf: zipfile.ZipFile) -> str | None:
    try:
        data = yaml.safe_load(zf.read("manifest.yaml"))
    except KeyError:
        return None
    if isinstance(data, dict) and isinstance(data.get("icon"), str):
        return data["icon"]
    return None


def _icon_candidates(filename: str) -> list[str]:
    name = filename.lstrip("./")
    base = name.rsplit("/", 1)[-1]
    return [name, f"_assets/{name}", f"_assets/{base}", f"./_assets/{base}"]


def extract_capabilities(manifest: Any, pkg: bytes) -> dict:
    """按类别提取工具 / 事件明细。"""
    category = getattr(manifest, "category", None)
    if category == PluginCategory.Tool:
        tools = _extract_tools(getattr(manifest.plugins, "tools", None) or [], pkg)
        return {"tools": tools}
    if category == PluginCategory.Trigger:
        events = _extract_trigger_events(getattr(manifest.plugins, "triggers", None) or [], pkg)
        return {"events": events}
    return {}


def _read_yaml(zf: zipfile.ZipFile, name: str) -> Any | None:
    try:
        text = zf.read(name).decode("utf-8", errors="replace")
    except KeyError:
        return None
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return None


def _extract_tools(provider_paths: list[str], pkg: bytes) -> list[dict]:
    tools: list[dict] = []
    with zipfile.ZipFile(io.BytesIO(pkg)) as zf:
        for provider_path in provider_paths:
            provider = _read_yaml(zf, provider_path)
            if not isinstance(provider, dict):
                continue
            for tool_path in provider.get("tools") or []:
                tool = _read_yaml(zf, tool_path)
                if not isinstance(tool, dict):
                    continue
                identity = tool.get("identity") or {}
                tools.append(
                    {
                        "name": identity.get("name"),
                        "label": identity.get("label"),
                        "description": (tool.get("description") or {}).get("human"),
                        "parameters": _parameters(tool.get("parameters")),
                    }
                )
    return tools


def _extract_trigger_events(trigger_paths: list[str], pkg: bytes) -> list[dict]:
    events: list[dict] = []
    with zipfile.ZipFile(io.BytesIO(pkg)) as zf:
        for trigger_path in trigger_paths:
            provider = _read_yaml(zf, trigger_path)
            if not isinstance(provider, dict):
                continue
            for event in provider.get("events") or []:
                if not isinstance(event, dict):
                    continue
                identity = event.get("identity") or {}
                events.append(
                    {
                        "name": event.get("name") or identity.get("name"),
                        "label": identity.get("label"),
                        "description": event.get("description"),
                        "parameters": _parameters(event.get("parameters")),
                    }
                )
    return events


def _parameters(params: list | None) -> list[dict]:
    result: list[dict] = []
    for p in params or []:
        if not isinstance(p, dict):
            continue
        result.append(
            {
                "name": p.get("name"),
                "type": p.get("type"),
                "required": bool(p.get("required")),
            }
        )
    return result
