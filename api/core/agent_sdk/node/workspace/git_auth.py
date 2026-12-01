"""Temporary credentials and SSH transport files for one Git operation."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import secrets
import shlex
import shutil
import sys
import tempfile
import time
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from core.agent_sdk.node.workspace.git_repository import GitValidationError, validate_ssh_repository_url

_SSH_TEMP_PREFIX = "workspace-git-ssh-"
_SSH_EXECUTABLE = "/usr/bin/ssh"
_SSH_KEYGEN_EXECUTABLE = "/usr/bin/ssh-keygen"
_SSH_PEM_HEADER = re.compile(
    r"-----BEGIN (OPENSSH PRIVATE KEY|RSA PRIVATE KEY|EC PRIVATE KEY|DSA PRIVATE KEY|PRIVATE KEY)-----"
)
_BASE64_LINE = re.compile(r"[A-Za-z0-9+/]+={0,2}")
_SSH_OPTIONS = (
    "BatchMode=yes",
    "StdinNull=no",
    "StrictHostKeyChecking=no",
    "UserKnownHostsFile=/dev/null",
    "UpdateHostKeys=no",
    "VerifyHostKeyDNS=no",
    "CheckHostIP=no",
    "NoHostAuthenticationForLocalhost=no",
    "ProxyUseFdpass=no",
    "GlobalKnownHostsFile=/dev/null",
    "IdentitiesOnly=yes",
    "IdentityAgent=none",
    "PreferredAuthentications=publickey",
    "PubkeyAuthentication=yes",
    "PasswordAuthentication=no",
    "KbdInteractiveAuthentication=no",
    "NumberOfPasswordPrompts=0",
    "AddKeysToAgent=no",
    "ForwardAgent=no",
    "ForwardX11=no",
    "ClearAllForwardings=yes",
    "PermitLocalCommand=no",
    "RequestTTY=no",
    "SessionType=default",
    "ControlMaster=no",
    "ControlPersist=no",
    "ControlPath=none",
    "ConnectionAttempts=1",
    "ConnectTimeout=20",
    "CanonicalizeHostname=no",
    "SendEnv=-*",
)


class GitAuthError(Exception):
    pass


@dataclass(frozen=True)
class GitAuth:
    env: dict[str, str]
    config: tuple[str, ...]
    validate_argv: tuple[str, ...] = ()


@asynccontextmanager
async def temporary_git_auth(
    data_path: Path,
    auth: Mapping[str, str],
    proxy_url: str,
    *,
    url: str | None = None,
) -> AsyncIterator[GitAuth]:
    if not isinstance(proxy_url, str) or not proxy_url or "\x00" in proxy_url:
        raise GitAuthError from None
    if not isinstance(auth, Mapping):
        raise GitAuthError from None
    if auth.get("type") == "ssh_key":
        async with _temporary_ssh_auth(auth, proxy_url, url=url) as value:
            yield value
        return
    async with _temporary_basic_auth(data_path, auth, proxy_url) as value:
        yield value


def cleanup_expired_ssh_auth(*, root: Path | None = None, now: float | None = None) -> None:
    """Best-effort removal of stale, owned SSH directories after a Node crash."""
    temporary_root = root if root is not None else Path(tempfile.gettempdir())
    current_time = time.time() if now is None else now
    try:
        entries = os.scandir(temporary_root)
    except OSError:
        return
    with entries:
        for entry in entries:
            if not entry.name.startswith(_SSH_TEMP_PREFIX):
                continue
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                info = entry.stat(follow_symlinks=False)
                if info.st_uid != os.getuid() or current_time - info.st_mtime <= 24 * 60 * 60:
                    continue
                shutil.rmtree(entry.path, ignore_errors=True)
            except OSError:
                continue


@asynccontextmanager
async def _temporary_basic_auth(
    data_path: Path,
    auth: Mapping[str, str],
    proxy_url: str,
) -> AsyncIterator[GitAuth]:
    if set(auth) != {"type", "username", "secret"} or auth.get("type") != "basic":
        raise GitAuthError from None
    username = auth.get("username")
    secret = auth.get("secret")
    if (
        not isinstance(username, str)
        or not username
        or not isinstance(secret, str)
        or not secret
        or "\x00" in username
        or "\x00" in secret
    ):
        raise GitAuthError from None

    staging_root = data_path / "import-staging"
    staging_root.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix="git-auth-", dir=staging_root))
    os.chmod(directory, 0o700)
    suffix = secrets.token_hex(16).upper()
    username_name = f"WORKSPACE_GIT_USERNAME_{suffix}"
    secret_name = f"WORKSPACE_GIT_SECRET_{suffix}"
    script = directory / "askpass.sh"
    # Only random environment variable names are persisted. Neither credential
    # value occurs in this file, the clone URL, or any subprocess argument.
    script.write_text(
        "#!/bin/sh\n"
        'case "$1" in\n'
        "  *Username*) printf '%s\\n' \"$" + username_name + '" ;;\n'
        "  *) printf '%s\\n' \"$" + secret_name + '" ;;\n'
        "esac\n",
        encoding="utf-8",
    )
    os.chmod(script, 0o700)
    try:
        yield GitAuth(
            env={
                username_name: username,
                secret_name: secret,
                "GIT_ASKPASS": str(script),
                "GIT_TERMINAL_PROMPT": "0",
            },
            config=(
                f"http.proxy={proxy_url}",
                f"https.proxy={proxy_url}",
                "http.sslVerify=true",
                "http.followRedirects=false",
                "http.maxRedirects=0",
                "http.cookieFile=",
                "http.saveCookies=false",
                "credential.helper=",
                "core.hooksPath=/dev/null",
                "core.fsmonitor=false",
                "core.untrackedCache=false",
                "submodule.recurse=false",
                "fetch.recurseSubmodules=false",
                "filter.lfs.required=false",
                "filter.lfs.clean=cat",
                "filter.lfs.smudge=cat",
                "filter.lfs.process=",
            ),
        )
    finally:
        await asyncio.to_thread(shutil.rmtree, directory, ignore_errors=True)


@asynccontextmanager
async def _temporary_ssh_auth(
    auth: Mapping[str, str],
    proxy_url: str,
    *,
    url: str | None,
) -> AsyncIterator[GitAuth]:
    if set(auth) != {"type", "private_key"}:
        raise GitAuthError from None
    private_key = _normalize_private_key(auth.get("private_key"))
    try:
        expected_hostname = urlsplit(validate_ssh_repository_url(url)).hostname
    except GitValidationError:
        raise GitAuthError from None
    if expected_hostname is None:
        raise GitAuthError

    directory = Path(tempfile.mkdtemp(prefix=_SSH_TEMP_PREFIX))
    os.chmod(directory, 0o700)
    identity = directory / "identity"
    proxy_config = directory / "proxy.json"
    wrapper = directory / "git-ssh.sh"
    try:
        _write_private_file(identity, private_key)
        _write_private_file(
            proxy_config,
            json.dumps({"proxy_url": proxy_url}, ensure_ascii=True, separators=(",", ":")) + "\n",
        )
        helper = Path(__file__).with_name("ssh_proxy.py").resolve()
        proxy_command = " ".join(
            (
                _quote_proxy_path(Path(sys.executable).resolve()),
                _quote_proxy_path(helper),
                _quote_proxy_path(proxy_config),
                "%h",
                "%p",
            )
        )
        arguments = [
            _SSH_EXECUTABLE,
            "-F",
            "/dev/null",
            "-T",
            *(item for option in _SSH_OPTIONS for item in ("-o", option)),
            "-o",
            f"IdentityFile={_quote_openssh_path(identity)}",
            "-o",
            f"ProxyCommand={proxy_command}",
        ]
        _write_executable_file(
            wrapper,
            _build_ssh_wrapper(arguments, identity=identity, expected_hostname=expected_hostname),
        )
        yield GitAuth(
            env={
                "GIT_SSH": str(wrapper),
                "GIT_SSH_COMMAND": shlex.quote(str(wrapper)),
                "GIT_SSH_VARIANT": "ssh",
                "GIT_TERMINAL_PROMPT": "0",
            },
            config=(
                "credential.helper=",
                "core.hooksPath=/dev/null",
                "core.fsmonitor=false",
                "core.untrackedCache=false",
                "submodule.recurse=false",
                "fetch.recurseSubmodules=false",
                "protocol.version=0",
                "filter.lfs.required=false",
                "filter.lfs.clean=cat",
                "filter.lfs.smudge=cat",
                "filter.lfs.process=",
            ),
            validate_argv=(_SSH_KEYGEN_EXECUTABLE, "-y", "-P", "", "-f", str(identity)),
        )
    finally:
        await asyncio.to_thread(shutil.rmtree, directory, ignore_errors=True)


def _quote_openssh_path(path: Path) -> str:
    escaped = str(path).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{escaped}"'


def _quote_proxy_path(path: Path) -> str:
    # OpenSSH expands percent tokens before ProxyCommand reaches the shell.
    return shlex.quote(str(path).replace("%", "%%"))


def _build_ssh_wrapper(arguments: list[str], *, identity: Path, expected_hostname: str) -> str:
    # -F /dev/null ignores only the per-user file. OpenSSH still appends system
    # identity/certificate files, so probe the effective configuration and fail
    # closed before the real invocation if a system file changes a transport input.
    required_scalars = {
        "nohostauthenticationforlocalhost": "no",
        "proxyusefdpass": "no",
        "sessiontype": "default",
        "stdinnull": "no",
        "stricthostkeychecking": "no",
        "userknownhostsfile": "/dev/null",
        "globalknownhostsfile": "/dev/null",
    }
    return (
        f"#!{Path(sys.executable).resolve()}\n"
        "import os\n"
        "import subprocess\n"
        "import sys\n\n"
        f"_SSH = {_SSH_EXECUTABLE!r}\n"
        f"_ARGUMENTS = {arguments[1:]!r}\n"
        f"_IDENTITY = {str(identity)!r}\n"
        f"_EXPECTED_HOSTNAME = {expected_hostname!r}\n"
        f"_REQUIRED_SCALARS = {required_scalars!r}\n\n"
        "def fail():\n"
        "    os.write(2, b'WORKSPACE_GIT_SSH_CONFIG_FAILED\\n')\n"
        "    raise SystemExit(1)\n\n"
        "def main():\n"
        "    supplied = sys.argv[1:]\n"
        "    probe = [_SSH, *_ARGUMENTS]\n"
        "    if '-G' not in supplied:\n"
        "        probe.append('-G')\n"
        "    probe.extend(supplied)\n"
        "    try:\n"
        "        result = subprocess.run(\n"
        "            probe,\n"
        "            stdin=subprocess.DEVNULL,\n"
        "            stdout=subprocess.PIPE,\n"
        "            stderr=subprocess.PIPE,\n"
        "            timeout=20,\n"
        "            check=False,\n"
        "        )\n"
        "        if result.returncode != 0:\n"
        "            fail()\n"
        "        effective = {}\n"
        "        for line in result.stdout.decode('utf-8').splitlines():\n"
        "            key, separator, value = line.partition(' ')\n"
        "            if separator:\n"
        "                effective.setdefault(key, []).append(value)\n"
        "        # OpenSSH 8.9 omits `host` from ssh -G output. Compare hostname\n"
        "        # with the trusted host already validated in the repository URL.\n"
        "        hostnames = effective.get('hostname', [])\n"
        "        if [value.lower() for value in hostnames] != [_EXPECTED_HOSTNAME]:\n"
        "            fail()\n"
        "        if effective.get('port') != ['22']:\n"
        "            fail()\n"
        "        for key, expected in _REQUIRED_SCALARS.items():\n"
        "            values = effective.get(key)\n"
        "            if values is None or len(values) != 1:\n"
        "                fail()\n"
        "            actual = values[0].lower()\n"
        "            actual = {'true': 'yes', 'false': 'no'}.get(actual, actual)\n"
        "            if actual != expected:\n"
        "                fail()\n"
        "        if effective.get('sendenv'):\n"
        "            fail()\n"
        "        if effective.get('hostkeyalias') or effective.get('knownhostscommand'):\n"
        "            fail()\n"
        "        if effective.get('certificatefile'):\n"
        "            fail()\n"
        "        escaped_identity = _IDENTITY.replace('%', '%%')\n"
        "        if effective.get('identityfile') not in ([_IDENTITY], [escaped_identity]):\n"
        "            fail()\n"
        "        if len(effective.get('proxycommand', [])) != 1:\n"
        "            fail()\n"
        "        os.execv(_SSH, [_SSH, *_ARGUMENTS, *supplied])\n"
        "    except SystemExit:\n"
        "        raise\n"
        "    except Exception:\n"
        "        fail()\n\n"
        "main()\n"
    )


def _normalize_private_key(private_key: object) -> str:
    if not isinstance(private_key, str) or "\x00" in private_key:
        raise GitAuthError from None
    try:
        if len(private_key.encode("utf-8")) > 64 * 1024:
            raise GitAuthError from None
    except UnicodeError:
        raise GitAuthError from None
    normalized = private_key.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if len(lines) < 4 or lines[-1] != "":
        raise GitAuthError from None
    header = _SSH_PEM_HEADER.fullmatch(lines[0])
    if header is None or lines[-2] != f"-----END {header.group(1)}-----":
        raise GitAuthError from None
    body_lines = lines[1:-2]
    if not body_lines or any(_BASE64_LINE.fullmatch(line) is None for line in body_lines):
        raise GitAuthError from None
    body = "".join(body_lines)
    try:
        decoded = base64.b64decode(body, validate=True)
    except ValueError:
        raise GitAuthError from None
    if not decoded or base64.b64encode(decoded).decode("ascii") != body:
        raise GitAuthError from None
    return normalized


def _write_private_file(path: Path, content: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)


def _write_executable_file(path: Path, content: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)
