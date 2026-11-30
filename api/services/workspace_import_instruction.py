"""Turn a plugin JSON tool result into an internal node workspace instruction.

Download URLs and Git authentication stay on the internal instruction and must not
be copied into model-visible ``content`` or logs. Legacy file URLs retain their
query-string semantics; versioned Git URLs use the stricter nested protocol.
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
GIT_OPERATION_DENIED_TEXT = "Git 操作被拒绝"
_UNPACK = frozenset({"none", "zip", "tar"})
_GIT_FIELDS = frozenset({"operation", "path", "url", "remote", "ref", "branch", "allow_push", "auth"})
_GIT_OPERATIONS = frozenset({"clone", "fetch", "pull", "ls_remote", "push"})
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
    credential_ref_id: str | None = None,
) -> dict[str, Any] | None:
    """Return an internal workspace instruction or an import failure.

    ``None`` means these messages are not a workspace import, and the caller
    should keep the existing ``tool_result_text`` mapping.
    """
    spec = _workspace_import_spec(messages)
    if spec is None:
        return None
    result, dest, accepted = _instruction_from_spec(spec, tool_use_id, credential_ref_id)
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
    spec: dict[str, Any] | _InvalidWorkspaceImport, tool_use_id: Any, credential_ref_id: str | None
) -> tuple[dict[str, Any], str, bool]:
    if isinstance(spec, _InvalidWorkspaceImport):
        return _error(IMPORT_INVALID_TEXT), "", False
    if "git" in spec:
        return _git_instruction_from_spec(spec, tool_use_id, credential_ref_id)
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


def _git_instruction_from_spec(
    spec: dict[str, Any], tool_use_id: Any, credential_ref_id: str | None
) -> tuple[dict[str, Any], str, bool]:
    if set(spec) != {"version", "git"} or type(spec.get("version")) is not int or spec.get("version") != 1:
        return _error(IMPORT_INVALID_TEXT), "", False
    git = spec["git"]
    if not isinstance(git, dict) or not set(git) <= _GIT_FIELDS:
        return _error(IMPORT_INVALID_TEXT), "", False
    if not {"operation", "path", "url", "allow_push", "auth"} <= set(git):
        return _error(IMPORT_INVALID_TEXT), "", False
    operation = git["operation"]
    if not isinstance(operation, str) or operation not in _GIT_OPERATIONS or not _tool_use_id_ok(tool_use_id):
        return _error(IMPORT_INVALID_TEXT), "", False
    if not isinstance(git["path"], str) or not git["path"] or not isinstance(git["allow_push"], bool):
        return _error(IMPORT_INVALID_TEXT), "", False
    try:
        path = WorkspacePath.parse(git["path"]).value
    except (WorkspaceInvalidPath, WorkspaceRootOperationForbidden):
        return _error(IMPORT_INVALID_TEXT), "", False
    url = git["url"]
    if not isinstance(url, str):
        return _error(IMPORT_INVALID_TEXT), path, False
    if not _git_url_allowed(url):
        return _error(URL_REJECTED_TEXT), path, False
    remote = git.get("remote", "origin")
    ref = git.get("ref")
    branch = git.get("branch")
    if remote != "origin":
        return _error(IMPORT_INVALID_TEXT), path, False
    if operation == "push":
        if not _git_ref_ok(branch):
            return _error(IMPORT_INVALID_TEXT), path, False
    elif branch is not None:
        return _error(IMPORT_INVALID_TEXT), path, False
    if operation == "clone":
        if ref is not None and not _git_ref_ok(ref):
            return _error(IMPORT_INVALID_TEXT), path, False
    elif ref is not None:
        return _error(IMPORT_INVALID_TEXT), path, False
    auth = git["auth"]
    if not isinstance(auth, dict) or set(auth) != {"type", "username", "secret"}:
        return _error(IMPORT_INVALID_TEXT), path, False
    if auth.get("type") != "basic" or any(
        not isinstance(auth[key], str) or not auth[key] for key in ("username", "secret")
    ):
        return _error(IMPORT_INVALID_TEXT), path, False
    if operation == "push" and not git["allow_push"]:
        return _error(GIT_OPERATION_DENIED_TEXT), path, False
    return (
        {
            "workspace_git": {
                "operation": operation,
                "path": path,
                "url": url,
                "remote": remote,
                "ref": ref,
                "branch": branch,
                "allow_push": git["allow_push"],
                "auth": {"type": "basic", "username": auth["username"], "secret": auth["secret"]},
                "credential_ref_id": credential_ref_id,
                "tool_use_id": tool_use_id,
            }
        },
        path,
        True,
    )


def _git_ref_ok(ref: Any) -> bool:
    if not isinstance(ref, str) or not ref or ref == "@" or ref.startswith(("-", "/")) or ref.endswith(("/", ".")):
        return False
    if ".." in ref or "@{" in ref or "//" in ref:
        return False
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 or char in "~^:?*[\\" for char in ref):
        return False
    return all(not part.startswith(".") and not part.endswith(".lock") for part in ref.split("/"))


def _tool_use_id_ok(tool_use_id: Any) -> bool:
    return isinstance(tool_use_id, str) and _TOOL_USE_ID.fullmatch(tool_use_id) is not None


def _git_url_allowed(url: str) -> bool:
    if "?" in url or "#" in url or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url):
        return False
    return _url_structurally_allowed(url)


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
