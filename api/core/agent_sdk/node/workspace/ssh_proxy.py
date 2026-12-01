"""Fixed HTTP CONNECT proxy for the workspace Git SSH wrapper (stdlib only)."""

from __future__ import annotations

import base64
import ipaddress
import json
import os
import re
import select
import socket
import sys
from urllib.parse import unquote_to_bytes, urlsplit

PROXY_FAILURE_MARKER = b"WORKSPACE_GIT_SSH_PROXY_FAILED\n"
_CONFIG_LIMIT = 16 * 1024
_HEADER_LIMIT = 16 * 1024
_HANDSHAKE_TIMEOUT = 20.0
_IO_SIZE = 64 * 1024
_PENDING_LIMIT = 256 * 1024
_DNS_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_SUCCESS_LINE = re.compile(rb"HTTP/1\.[01] 200(?:[ \t][\x20-\x7e]*)?")


class _ProxyError(Exception):
    pass


def main() -> int:
    try:
        if len(sys.argv) != 4:
            raise _ProxyError from None
        proxy_url = _read_proxy_config(sys.argv[1])
        target = sys.argv[2]
        if not _valid_target(target) or sys.argv[3] != "22":
            raise _ProxyError from None
        _run(proxy_url, target)
    except Exception:
        _write_failure_marker()
        return 1
    return 0


def _read_proxy_config(path: str) -> str:
    with open(path, "rb") as handle:
        contents = handle.read(_CONFIG_LIMIT + 1)
    if len(contents) > _CONFIG_LIMIT:
        raise _ProxyError from None
    try:
        value = json.loads(contents.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise _ProxyError from None
    if not isinstance(value, dict) or set(value) != {"proxy_url"} or not isinstance(value["proxy_url"], str):
        raise _ProxyError from None
    return value["proxy_url"]


def _valid_target(target: object) -> bool:
    if (
        not isinstance(target, str)
        or not target
        or not target.isascii()
        or len(target) > 253
        or target.endswith(".")
        or any(ord(character) <= 32 or ord(character) == 127 for character in target)
        or _is_ip_literal(target)
        or any(_DNS_LABEL.fullmatch(label) is None for label in target.split("."))
    ):
        return False
    return True


def _is_ip_literal(hostname: str) -> bool:
    if ":" in hostname:
        return True
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        pass
    parts = hostname.split(".")
    if not 1 <= len(parts) <= 4 or any(not part for part in parts):
        return False
    for part in parts:
        lower = part.lower()
        if lower.startswith("0x"):
            if not lower[2:] or any(character not in "0123456789abcdef" for character in lower[2:]):
                return False
        elif not part.isdigit():
            return False
    try:
        values = []
        for part in parts:
            lower = part.lower()
            if lower.startswith("0x"):
                values.append(int(lower, 16))
            elif len(part) > 1 and part.startswith("0"):
                values.append(int(part, 8))
            else:
                values.append(int(part, 10))
        if len(values) == 1 and values[0] <= 0xFFFFFFFF:
            return True
        if len(values) == 2 and values[0] <= 0xFF and values[1] <= 0xFFFFFF:
            return True
        if len(values) == 3 and values[0] <= 0xFF and values[1] <= 0xFF and values[2] <= 0xFFFF:
            return True
        if len(values) == 4 and all(value <= 0xFF for value in values):
            return True
    except ValueError:
        return False
    return False


def _run(proxy_url: str, target: str) -> None:
    proxy_host, proxy_port, authorization = _parse_proxy_url(proxy_url)
    connection = socket.create_connection((proxy_host, proxy_port), timeout=_HANDSHAKE_TIMEOUT)
    try:
        connection.settimeout(_HANDSHAKE_TIMEOUT)
        request = bytearray(f"CONNECT {target}:22 HTTP/1.1\r\nHost: {target}:22\r\n".encode("ascii"))
        if authorization is not None:
            request.extend(b"Proxy-Authorization: Basic " + base64.b64encode(authorization) + b"\r\n")
        request.extend(b"\r\n")
        connection.sendall(request)
        _, initial = _read_response(connection)
        connection.settimeout(None)
        connection.setblocking(False)
        os.set_blocking(0, False)
        os.set_blocking(1, False)
        _forward(connection, initial)
    finally:
        connection.close()


def _parse_proxy_url(proxy_url: str) -> tuple[str, int, bytes | None]:
    if (
        not proxy_url
        or not proxy_url.isascii()
        or any(ord(character) <= 32 or ord(character) == 127 for character in proxy_url)
        or "\\" in proxy_url
    ):
        raise _ProxyError from None
    try:
        parsed = urlsplit(proxy_url)
        port = parsed.port
    except ValueError:
        raise _ProxyError from None
    if (
        parsed.scheme != "http"
        or not parsed.hostname
        or "%" in parsed.hostname
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise _ProxyError from None
    authorization = None
    if parsed.username is not None:
        username = unquote_to_bytes(parsed.username)
        password = unquote_to_bytes(parsed.password or "")
        authorization = username + b":" + password
    return parsed.hostname, port or 80, authorization


def _read_response(connection: socket.socket) -> tuple[bytes, bytes]:
    response = bytearray()
    while True:
        marker = response.find(b"\r\n\r\n")
        if marker >= 0:
            end = marker + 4
            if end > _HEADER_LIMIT:
                raise _ProxyError from None
            header = bytes(response[:end])
            if _SUCCESS_LINE.fullmatch(header.split(b"\r\n", 1)[0]) is None:
                raise _ProxyError from None
            return header, bytes(response[end:])
        if len(response) >= _HEADER_LIMIT:
            raise _ProxyError from None
        chunk = connection.recv(_IO_SIZE)
        if not chunk:
            raise _ProxyError from None
        response.extend(chunk)


def _forward(connection: socket.socket, initial: bytes) -> None:
    to_proxy = bytearray()
    to_stdout = bytearray(initial)
    stdin_open = True
    proxy_read_open = True
    proxy_write_open = True
    stdout_open = True

    while True:
        if not stdin_open and not to_proxy and proxy_write_open:
            connection.shutdown(socket.SHUT_WR)
            proxy_write_open = False
        if not proxy_read_open and not to_stdout and stdout_open:
            os.close(1)
            stdout_open = False
        if not stdout_open and not stdin_open and not to_proxy:
            return

        readers = []
        writers = []
        if stdin_open and len(to_proxy) < _PENDING_LIMIT:
            readers.append(0)
        if proxy_read_open and len(to_stdout) < _PENDING_LIMIT:
            readers.append(connection)
        if to_proxy:
            writers.append(connection)
        if to_stdout and stdout_open:
            writers.append(1)
        if not readers and not writers:
            raise _ProxyError from None
        readable, writable, _ = select.select(readers, writers, [])

        for stream in readable:
            if stream == 0:
                try:
                    chunk = os.read(0, _IO_SIZE)
                except BlockingIOError:
                    continue
                if chunk:
                    to_proxy.extend(chunk)
                else:
                    stdin_open = False
            else:
                try:
                    chunk = connection.recv(_IO_SIZE)
                except BlockingIOError:
                    continue
                if chunk:
                    to_stdout.extend(chunk)
                else:
                    proxy_read_open = False

        for stream in writable:
            if stream == 1:
                if not to_stdout:
                    continue
                try:
                    written = os.write(1, to_stdout)
                except BlockingIOError:
                    continue
                del to_stdout[:written]
            else:
                if not to_proxy:
                    continue
                try:
                    written = connection.send(to_proxy)
                except BlockingIOError:
                    continue
                if written <= 0:
                    raise _ProxyError from None
                del to_proxy[:written]


def _write_failure_marker() -> None:
    remaining = memoryview(PROXY_FAILURE_MARKER)
    while remaining:
        try:
            written = os.write(2, remaining)
        except (OSError, ValueError):
            return
        if written <= 0:
            return
        remaining = remaining[written:]


if __name__ == "__main__":
    raise SystemExit(main())
