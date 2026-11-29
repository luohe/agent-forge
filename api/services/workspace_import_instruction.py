"""Turn a plugin JSON tool result into a node download instruction.

The download URL stays on the instruction the node fetches. It must not be copied
into model-visible ``content``. This structural check allows a query string and
does not call ``validate_outbound_url`` (that helper rejects query strings).
Hostname resolution happens on the node, before it opens the connection.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from core.agent_sdk.application.workspace.contracts import WorkspacePath
from core.agent_sdk.application.workspace.errors import WorkspaceInvalidPath, WorkspaceRootOperationForbidden
from core.tools.entities.tool_entities import ToolInvokeMessage

logger = logging.getLogger(__name__)

URL_REJECTED_TEXT = "下载地址被拒绝"
IMPORT_INVALID_TEXT = "导入参数无效"
_UNPACK = frozenset({"none", "zip", "tar"})
# Same shape the node enforces (url_import._TOOL_USE_ID): the id lands in file
# paths on the node, so it must stay within [A-Za-z0-9_-] to avoid traversal.
_TOOL_USE_ID = re.compile(r"^[A-Za-z0-9_-]{1,255}$")
_NOT_AN_IP = object()


class _InvalidWorkspaceImport:
    """More than one import, or an import value that is not an object."""


def workspace_download_instruction(
    messages: list[Any],
    *,
    tool_use_id: Any,
    app_id: str,
    runtime_role: str | None,
    tenant_id: str,
) -> dict[str, Any] | None:
    """Return a download instruction or an import failure.

    ``None`` means these messages are not a workspace import, and the caller
    should keep the existing ``tool_result_text`` mapping.
    """
    spec = _workspace_import_spec(messages)
    if spec is None:
        return None
    result, dest, accepted = _instruction_from_spec(spec, tool_use_id)
    logger.info(
        "workspace import tenant_id=%s app_id=%s runtime_role=%s dest=%s result=%s",
        tenant_id,
        app_id,
        runtime_role or "",
        dest,
        "accepted" if accepted else "rejected",
    )
    return result


def _workspace_import_spec(messages: list[Any]) -> dict[str, Any] | _InvalidWorkspaceImport | None:
    found: dict[str, Any] | None = None
    for message in messages:
        if getattr(message, "type", None) != ToolInvokeMessage.MessageType.JSON:
            continue
        body = getattr(getattr(message, "message", None), "json_object", None)
        if not isinstance(body, dict) or "workspace_import" not in body:
            continue
        if found is not None:
            return _InvalidWorkspaceImport()
        raw = body.get("workspace_import")
        if not isinstance(raw, dict):
            return _InvalidWorkspaceImport()
        found = raw
    return found


def _instruction_from_spec(
    spec: dict[str, Any] | _InvalidWorkspaceImport, tool_use_id: Any
) -> tuple[dict[str, Any], str, bool]:
    if isinstance(spec, _InvalidWorkspaceImport):
        return _error(IMPORT_INVALID_TEXT), "", False
    url = spec.get("url")
    dest_raw = spec.get("dest")
    unpack = spec.get("unpack", "none")
    if not isinstance(url, str) or not url or not isinstance(dest_raw, str) or not dest_raw:
        return _error(IMPORT_INVALID_TEXT), "", False
    if not isinstance(unpack, str) or unpack not in _UNPACK:
        return _error(IMPORT_INVALID_TEXT), "", False
    if not _tool_use_id_ok(tool_use_id):
        return _error(IMPORT_INVALID_TEXT), "", False
    try:
        dest = WorkspacePath.parse(dest_raw).value
    except (WorkspaceInvalidPath, WorkspaceRootOperationForbidden):
        return _error(IMPORT_INVALID_TEXT), "", False
    if not _url_structurally_allowed(url):
        return _error(URL_REJECTED_TEXT), dest, False
    return (
        {
            "workspace_download": {
                "url": url,
                "dest": dest,
                "unpack": unpack,
                "tool_use_id": tool_use_id,
            }
        },
        dest,
        True,
    )


def _tool_use_id_ok(tool_use_id: Any) -> bool:
    return isinstance(tool_use_id, str) and _TOOL_USE_ID.fullmatch(tool_use_id) is not None


def _url_structurally_allowed(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        return False
    try:
        _ = parsed.port
    except ValueError:
        return False
    literal = _ip_literal(parsed.hostname)
    if literal is _NOT_AN_IP:
        return True
    if literal is None:
        return False
    if not isinstance(literal, ipaddress.IPv4Address | ipaddress.IPv6Address):
        return False
    # Network destination policy is enforced by the mandatory egress proxy.
    # Keep strict IP parsing here to avoid downloader/parser discrepancies.
    return True


def _ip_literal(hostname: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None | object:
    """Return a parsed IP literal, ``_NOT_AN_IP`` for a hostname, or None to reject."""
    host = hostname.removesuffix(".")
    if not host:
        return _NOT_AN_IP
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    if ":" in host or not _ipv4_literal_shape(host):
        return None if ":" in host else _NOT_AN_IP
    try:
        return _inet_aton(host)
    except ValueError:
        return None


def _ipv4_literal_shape(host: str) -> bool:
    parts = host.split(".")
    if not 1 <= len(parts) <= 4 or any(part == "" for part in parts):
        return False
    for part in parts:
        lower = part.lower()
        if lower.startswith("0x"):
            digits = lower[2:]
            if not digits or any(char not in "0123456789abcdef" for char in digits):
                return False
            continue
        if not part.isdigit():
            return False
    return True


def _inet_aton(host: str) -> ipaddress.IPv4Address:
    parts = [_parse_ipv4_part(part) for part in host.split(".")]
    if len(parts) == 1:
        value = parts[0]
        if value > 0xFFFFFFFF:
            raise ValueError
    elif len(parts) == 2:
        if parts[0] > 0xFF or parts[1] > 0xFFFFFF:
            raise ValueError
        value = (parts[0] << 24) | parts[1]
    elif len(parts) == 3:
        if parts[0] > 0xFF or parts[1] > 0xFF or parts[2] > 0xFFFF:
            raise ValueError
        value = (parts[0] << 24) | (parts[1] << 16) | parts[2]
    else:
        if any(part > 0xFF for part in parts):
            raise ValueError
        value = (parts[0] << 24) | (parts[1] << 16) | (parts[2] << 8) | parts[3]
    return ipaddress.IPv4Address(value)


def _parse_ipv4_part(part: str) -> int:
    lower = part.lower()
    if lower.startswith("0x"):
        return int(lower, 16)
    if len(part) > 1 and part.startswith("0"):
        return int(part, 8)
    return int(part, 10)


def _error(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "is_error": True}
