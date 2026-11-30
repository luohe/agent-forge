"""Temporary, secret-free askpass adapter for one Git operation."""

from __future__ import annotations

import asyncio
import os
import secrets
import shutil
import tempfile
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path


class GitAuthError(Exception):
    pass


@dataclass(frozen=True)
class GitAuth:
    env: dict[str, str]
    config: tuple[str, ...]


@asynccontextmanager
async def temporary_git_auth(
    data_path: Path,
    auth: Mapping[str, str],
    proxy_url: str,
) -> AsyncIterator[GitAuth]:
    if not isinstance(proxy_url, str) or not proxy_url or "\x00" in proxy_url:
        raise GitAuthError from None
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
