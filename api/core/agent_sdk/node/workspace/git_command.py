"""Run the fixed Git command templates without a shell or inherited configuration."""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

_GIT_EXECUTABLE = shutil.which("git") or "/usr/bin/git"
_OUTPUT_LIMIT = 1024 * 1024
_POLL_SECONDS = 0.2
_TERMINATE_GRACE_SECONDS = 0.5


class GitCommandError(Exception):
    """A Git failure with a fixed diagnostic category, never raw upstream stderr."""

    def __init__(self, returncode: int | None = None, *, reason: str = "command_failed") -> None:
        super().__init__("git command failed")
        self.returncode = returncode
        self.reason = reason


class GitCommandTimeoutError(GitCommandError):
    def __init__(self) -> None:
        super().__init__(None)


@dataclass(frozen=True)
class GitCommandResult:
    stdout: bytes
    stdout_truncated: bool = False


def git_executable() -> str:
    return _GIT_EXECUTABLE


def base_git_argv(repo: Path | None = None) -> list[str]:
    argv = [_GIT_EXECUTABLE]
    if repo is not None:
        # The root Node operates on repositories owned by the Runner UID. Trust
        # only this exact repository; never enable the safe.directory=* wildcard.
        argv.extend(["-c", f"safe.directory={repo.absolute()}"])
    return argv


def clone_argv(url: str, staging: Path, *, ref: str | None) -> list[str]:
    argv = base_git_argv() + ["clone", "--progress", "--origin", "origin"]
    if ref is not None:
        argv.append("--no-checkout")
    argv.extend(["--", url, str(staging)])
    return argv


def checkout_argv(repo: Path, ref: str) -> list[str]:
    return base_git_argv(repo) + ["-C", str(repo), "checkout", "--no-guess", ref, "--"]


def checkout_branch_argv(repo: Path, branch: str, remote_ref: str) -> list[str]:
    return base_git_argv(repo) + [
        "-C",
        str(repo),
        "checkout",
        "--no-guess",
        "--track",
        "-b",
        branch,
        remote_ref,
        "--",
    ]


def fetch_argv(repo: Path) -> list[str]:
    return base_git_argv(repo) + ["-C", str(repo), "fetch", "--progress", "origin"]


def pull_argv(repo: Path) -> list[str]:
    return base_git_argv(repo) + ["-C", str(repo), "pull", "--ff-only", "origin"]


def ls_remote_argv(repo: Path) -> list[str]:
    return base_git_argv(repo) + ["-C", str(repo), "ls-remote", "--heads", "--tags", "origin"]


def push_argv(repo: Path, branch: str) -> list[str]:
    return base_git_argv(repo) + [
        "-C",
        str(repo),
        "push",
        "--porcelain",
        "--no-force",
        "--no-follow-tags",
        "--recurse-submodules=no",
        "--no-verify",
        "origin",
        f"HEAD:refs/heads/{branch}",
    ]


def config_argv(repo: Path, *args: str) -> list[str]:
    # Explicit-file reads do not perform repository setup or honor core.worktree.
    return base_git_argv() + ["config", "--file", str(repo / ".git" / "config"), "--no-includes", *args]


def local_argv(repo: Path, *args: str) -> list[str]:
    return base_git_argv(repo) + ["-C", str(repo), *args]


def status_argv(repo: Path) -> list[str]:
    # A read-only dirty check must not refresh and replace the Runner-owned index.
    argv = base_git_argv(repo)
    argv.insert(1, "--no-optional-locks")
    return argv + ["-C", str(repo), "status", "--porcelain=v1"]


def check_branch_argv(branch: str) -> list[str]:
    return base_git_argv() + ["check-ref-format", "--branch", branch]


def scrubbed_environment(overrides: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return a minimal environment. Callers cannot replace the isolation keys."""
    environment = {
        "PATH": f"{Path(_GIT_EXECUTABLE).parent}:/usr/local/bin:/usr/bin:/bin",
        "HOME": os.devnull,
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_EDITOR": ":",
        "GIT_PAGER": "cat",
        "GIT_LFS_SKIP_SMUDGE": "1",
    }
    if overrides:
        environment.update(overrides)
    # These are security boundaries, not customizable subprocess settings.
    environment.update(
        {
            "HOME": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_EDITOR": ":",
            "GIT_PAGER": "cat",
            "GIT_LFS_SKIP_SMUDGE": "1",
        }
    )
    return environment


class GitCommandRunner:
    """Async process runner with one idle deadline and process-group cleanup."""

    async def run(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        idle_seconds: float = 60.0,
        on_activity: Callable[[], None] | None = None,
        poll: Callable[[], None] | None = None,
    ) -> GitCommandResult:
        if not argv or any(not isinstance(value, str) or "\x00" in value for value in argv):
            raise GitCommandError
        environment = scrubbed_environment(env)
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
            start_new_session=True,
        )
        try:
            return await self._communicate(
                process,
                idle_seconds=idle_seconds,
                on_activity=on_activity,
                poll=poll,
                ssh_transport=bool(environment.get("GIT_SSH") or environment.get("GIT_SSH_COMMAND")),
            )
        except BaseException:
            await _terminate_process_group(process)
            raise

    async def _communicate(
        self,
        process: asyncio.subprocess.Process,
        *,
        idle_seconds: float,
        on_activity: Callable[[], None] | None,
        poll: Callable[[], None] | None,
        ssh_transport: bool = False,
    ) -> GitCommandResult:
        assert process.stdout is not None
        assert process.stderr is not None
        stdout = bytearray()
        stderr = bytearray()
        stdout_truncated = False
        reads = {
            asyncio.create_task(process.stdout.read(64 * 1024)): False,
            asyncio.create_task(process.stderr.read(64 * 1024)): True,
        }
        last_activity = time.monotonic()
        last_poll = last_activity
        try:
            while reads:
                now = time.monotonic()
                if now - last_activity > idle_seconds:
                    raise GitCommandTimeoutError
                if poll is not None and now - last_poll >= _POLL_SECONDS:
                    poll()
                    last_poll = now
                timeout = min(_POLL_SECONDS, max(0.001, idle_seconds - (now - last_activity)))
                done, _ = await asyncio.wait(reads, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    continue
                for task in done:
                    is_stderr = reads.pop(task)
                    chunk = task.result()
                    last_activity = time.monotonic()
                    if on_activity is not None:
                        on_activity()
                    if not chunk:
                        continue
                    target = stderr if is_stderr else stdout
                    remaining = _OUTPUT_LIMIT - len(target)
                    if remaining > 0:
                        target.extend(chunk[:remaining])
                    if not is_stderr and len(chunk) > remaining:
                        stdout_truncated = True
                    stream = process.stderr if is_stderr else process.stdout
                    reads[asyncio.create_task(stream.read(64 * 1024))] = is_stderr
            returncode = await process.wait()
            if returncode != 0:
                # Keep bounded stderr local. Only a fixed category crosses this boundary.
                raise GitCommandError(returncode, reason=_failure_reason(bytes(stderr), ssh_transport=ssh_transport))
            return GitCommandResult(bytes(stdout), stdout_truncated)
        finally:
            for task in reads:
                task.cancel()
            await asyncio.gather(*reads, return_exceptions=True)


def _failure_reason(stderr: bytes, *, ssh_transport: bool = False) -> str:
    """Classify known Git failures without retaining or exposing upstream text."""
    text = stderr.decode("utf-8", "replace").lower()
    if ssh_transport:
        if any(
            marker in text
            for marker in (
                "workspace_git_ssh_proxy_failed",
                "workspace_git_ssh_config_failed",
            )
        ):
            return "ssh_network_failed"
        if (
            "permission denied (publickey" in text
            or "permission denied(publickey" in text
            or "invalid key" in text
            or "signing failed" in text
            or ("load key" in text and "invalid format" in text)
        ):
            return "ssh_authentication_failed"
        if any(
            marker in text
            for marker in (
                "connection reset",
                "ssh_exchange_identification",
                "kex_exchange_identification",
                "connection closed by",
                "no route to host",
            )
        ):
            return "ssh_network_failed"
    if any(
        marker in text
        for marker in (
            "authentication failed",
            "invalid username or password",
            "could not read username",
            "could not read password",
            "access denied",
            "permission denied",
            "not allowed",
            "repository not found",
            "project not found",
            "could not be found",
            "returned error: 401",
            "returned error: 403",
            "returned error: 404",
        )
    ):
        return "authentication_failed"
    if any(
        marker in text
        for marker in (
            "could not resolve host",
            "failed to connect",
            "connection refused",
            "connection timed out",
            "operation timed out",
            "ssl certificate problem",
            "proxy",
            "returned error: 502",
            "returned error: 503",
            "returned error: 504",
        )
    ):
        return "network_failed"
    return "command_failed"


async def _terminate_process_group(process: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    # The Git leader may exit while SSH/helper descendants still own the pipes.
    # Give the whole group the full grace period even when that leader is gone.
    await asyncio.sleep(_TERMINATE_GRACE_SECONDS)
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    await process.wait()
