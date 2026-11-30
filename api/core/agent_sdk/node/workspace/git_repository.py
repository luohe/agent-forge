"""Non-secret repository bindings and local Git safety checks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from core.agent_sdk.node.workspace.git_command import GitCommandResult, config_argv
from core.agent_sdk.node.workspace.url_import import ImportLimits

GIT_REPOSITORY_MISMATCH_TEXT = "Git 仓库不匹配"


class GitValidationError(Exception):
    pass


class GitRepositoryError(Exception):
    pass


class GitRepositoryQuotaError(Exception):
    pass


def validate_repository_url(url: Any) -> str:
    if not isinstance(url, str) or not url or any(ord(character) <= 32 or ord(character) == 127 for character in url):
        raise GitValidationError
    if "\\" in url:
        raise GitValidationError
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as error:
        raise GitValidationError from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or not parsed.path
        or parsed.path == "/"
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise GitValidationError
    return url


def validate_ref(ref: Any) -> str | None:
    if ref is None:
        return None
    if not isinstance(ref, str) or not ref or len(ref) > 1024:
        raise GitValidationError
    if ref.startswith("-") or ".." in ref or "@{" in ref or "\\" in ref:
        raise GitValidationError
    if any(ord(character) <= 32 or ord(character) == 127 for character in ref):
        raise GitValidationError
    return ref


def validate_branch(branch: Any) -> str:
    if validate_ref(branch) is None:
        raise GitValidationError
    assert isinstance(branch, str)
    if branch in {"@", "HEAD"} or branch.startswith("/") or branch.endswith(("/", ".")):
        raise GitValidationError
    components = branch.split("/")
    if any(not component or component.startswith(".") or component.endswith(".lock") for component in components):
        raise GitValidationError
    # check-ref-format is also executed by the executor. These exclusions avoid
    # ambiguous refspecs and option-like values before spawning that process.
    if any(character in branch for character in ":?*[~^"):
        raise GitValidationError
    return branch


def binding_path(data_path: Path, path: str) -> Path:
    digest = hashlib.sha256(path.encode()).hexdigest()
    return data_path / "import-results" / "git-repositories" / f"{digest}.json"


def load_binding(data_path: Path, path: str, origin_url: str, credential_ref_id: str) -> None:
    try:
        value = json.loads(binding_path(data_path, path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise GitRepositoryError from error
    if not isinstance(value, dict) or set(value) != {"path", "origin_url", "credential_ref_id"}:
        raise GitRepositoryError
    if (
        value.get("path") != path
        or value.get("origin_url") != origin_url
        or value.get("credential_ref_id") != credential_ref_id
    ):
        raise GitRepositoryError


def write_binding(data_path: Path, path: str, origin_url: str, credential_ref_id: str) -> None:
    destination = binding_path(data_path, path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(
                {"path": path, "origin_url": origin_url, "credential_ref_id": credential_ref_id},
                handle,
                separators=(",", ":"),
            )
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def remove_binding(data_path: Path, path: str) -> None:
    binding_path(data_path, path).unlink(missing_ok=True)


def repository_usage(
    repo: Path,
    limits: ImportLimits | None = None,
    *,
    require_git: bool = True,
) -> tuple[int, int]:
    if repo.is_symlink() or not repo.is_dir():
        raise GitRepositoryError
    if require_git and ((repo / ".git").is_symlink() or not (repo / ".git").is_dir()):
        raise GitRepositoryError
    files = 0
    size = 0
    for root, directories, names in os.walk(repo, followlinks=False):
        root_path = Path(root)
        for name in directories:
            path = root_path / name
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
                raise GitRepositoryError
        for name in names:
            path = root_path / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode):
                raise GitRepositoryError
            files += 1
            size += info.st_size
        if limits is not None and (files > limits.max_files or size > limits.max_extracted_bytes):
            raise GitRepositoryQuotaError
    return files, size


async def validate_repository(
    repo: Path,
    run_local: Callable[[list[str]], Awaitable[GitCommandResult]],
    limits: ImportLimits,
) -> tuple[int, int]:
    """Validate config with includes disabled before any network-capable command."""
    usage = repository_usage(repo, limits)
    config = await run_local(config_argv(repo, "--name-only", "--null", "--list"))
    keys = [key.decode("utf-8", "strict").lower() for key in config.stdout.split(b"\x00") if key]
    if config.stdout_truncated or any(_dangerous_config_key(key) for key in keys):
        raise GitRepositoryError

    origin = await run_local(config_argv(repo, "--get-all", "remote.origin.url"))
    origins = origin.stdout.decode("utf-8", "strict").splitlines()
    if origin.stdout_truncated or len(origins) != 1:
        raise GitRepositoryError
    fetch = await run_local(config_argv(repo, "--get-all", "remote.origin.fetch"))
    if fetch.stdout_truncated or fetch.stdout.decode("utf-8", "strict").splitlines() != [
        "+refs/heads/*:refs/remotes/origin/*"
    ]:
        raise GitRepositoryError
    return usage


def validate_origin(configured_origin: str, expected_origin: str) -> None:
    if configured_origin != expected_origin:
        raise GitRepositoryError


def _dangerous_config_key(key: str) -> bool:
    if key.startswith(("url.", "include.", "includeif.", "credential.", "filter.", "http.", "https.", "ext.")):
        return True
    if key.startswith("remote.") and (
        key.endswith((".pushurl", ".push", ".uploadpack", ".receivepack", ".mirror", ".proxy"))
    ):
        return True
    if key.startswith("diff.") and key.endswith((".command", ".textconv", ".external")):
        return True
    if key.startswith("merge.") and key.endswith(".driver"):
        return True
    if key.startswith("mergetool.") and key.endswith((".cmd", ".path")):
        return True
    return key in {
        "alias.clone",
        "alias.fetch",
        "alias.pull",
        "alias.push",
        "core.askpass",
        "core.editor",
        "core.fsmonitor",
        "core.gitproxy",
        "core.hookspath",
        "core.pager",
        "core.sshcommand",
        "core.worktree",
        "diff.command",
        "diff.external",
        "fetch.recursesubmodules",
        "merge.command",
        "protocol.allow",
        "sequence.editor",
        "submodule.recurse",
    } or key.startswith("protocol.")


def parse_refs_stdout(result: GitCommandResult, cap: int = 200) -> tuple[list[str], bool]:
    refs: list[str] = []
    truncated = result.stdout_truncated
    lines = result.stdout.splitlines()
    if len(lines) > cap:
        truncated = True
    for line in lines[:cap]:
        try:
            object_name, separator, ref = line.decode("utf-8", "strict").partition("\t")
        except UnicodeDecodeError as error:
            raise GitRepositoryError from error
        if not separator or re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", object_name) is None:
            raise GitRepositoryError
        if not ref.startswith(("refs/heads/", "refs/tags/")) or validate_ref(ref) is None:
            raise GitRepositoryError
        refs.append(f"{object_name.lower()} {ref}")
    return refs, truncated
