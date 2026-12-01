"""Execute the version-1 workspace Git operations as an NDJSON-style event stream."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
from collections.abc import AsyncIterator, Callable, Mapping
from pathlib import Path
from typing import Any

from core.agent_sdk.node.workspace.git_auth import (
    GitAuth,
    GitAuthError,
    cleanup_expired_ssh_auth,
    temporary_git_auth,
)
from core.agent_sdk.node.workspace.git_command import (
    GitCommandError,
    GitCommandResult,
    GitCommandRunner,
    GitCommandTimeoutError,
    check_branch_argv,
    checkout_argv,
    checkout_branch_argv,
    clone_argv,
    fetch_argv,
    local_argv,
    ls_remote_argv,
    pull_argv,
    push_argv,
    status_argv,
)
from core.agent_sdk.node.workspace.git_repository import (
    GIT_REPOSITORY_MISMATCH_TEXT,
    GitRepositoryError,
    GitRepositoryQuotaError,
    GitValidationError,
    load_binding,
    parse_refs_stdout,
    remove_binding,
    repository_usage,
    validate_branch,
    validate_ref,
    validate_repository,
    validate_repository_url,
    validate_ssh_repository_url,
    write_binding,
)
from core.agent_sdk.node.workspace.ownership import chown_paths, chown_tree
from core.agent_sdk.node.workspace.url_import import (
    DEST_OCCUPIED_TEXT,
    IMPORT_IN_PROGRESS_TEXT,
    IMPORT_INVALID_TEXT,
    IMPORT_TOO_LARGE_TEXT,
    ImportLimits,
    WorkspacePath,
    _acquire_lock,
    _acquire_operation_lock,
    _disk_free,
    _ensure_dir,
    _ImportFailedError,
    _open_parent_directory,
    _reject_symlinks,
    _release_lock,
    _release_operation_lock,
    _require_dest,
    _require_tool_use_id,
    _reserve_disk,
    _rollback,
    _run_sync_to_completion,
    _staging_dir,
)

logger = logging.getLogger(__name__)

GIT_INVALID_TEXT = IMPORT_INVALID_TEXT
GIT_IN_PROGRESS_TEXT = IMPORT_IN_PROGRESS_TEXT
GIT_TOO_LARGE_TEXT = IMPORT_TOO_LARGE_TEXT
GIT_INCOMPLETE_TEXT = "Git 操作未完成"
GIT_AUTH_FAILED_TEXT = "Git 认证或仓库权限校验失败，请检查 ERP、Git HTTPS 密码和仓库权限"
GIT_SSH_AUTH_FAILED_TEXT = "Git SSH 认证或仓库权限校验失败，请检查私钥和仓库权限"
GIT_NETWORK_FAILED_TEXT = "Git 网络连接失败，请稍后重试"
GIT_DENIED_TEXT = "Git 操作被拒绝"
_OPERATIONS = {"clone", "fetch", "pull", "ls_remote", "push"}
_KEEPALIVE_SECONDS = 1.0


async def run_workspace_git(
    *,
    data_path: Path,
    operation: str,
    path: str,
    url: str,
    remote: str = "origin",
    ref: str | None = None,
    branch: str | None = None,
    allow_push: bool = False,
    auth: Mapping[str, str],
    credential_ref_id: str,
    tool_use_id: str,
    proxy_url: str | None,
    limits: ImportLimits,
    serving: bool = True,
    app_id: str = "",
    runtime_role: str = "",
    command_runner: GitCommandRunner | None = None,
    disk_free: Callable[[Path], int] | None = None,
    container_uid: int | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Run one fixed operation. No event contains a URL, auth value, or stderr."""
    runner = command_runner or GitCommandRunner()
    parsed_path: WorkspacePath | None = None
    result_path = path if isinstance(path, str) else ""
    origin_url = ""
    staging: Path | None = None
    operation_acquired = False
    lock_acquired = False
    binding_written = False
    landed = False
    completed = False
    created: list[Path] = []
    workspace = data_path / "workspace"
    try:
        if not serving or not proxy_url:
            raise _GitFailedError(GIT_INCOMPLETE_TEXT)
        parsed_path = _require_dest(path)
        result_path = parsed_path.value
        _require_tool_use_id(tool_use_id)
        auth_type = _validate_auth(auth)
        operation, origin_url, ref, branch = _validate_operation(
            operation, remote, url, ref, branch, allow_push, auth_type
        )
        if (
            not isinstance(credential_ref_id, str)
            or not credential_ref_id
            or len(credential_ref_id) > 1024
            or any(ord(character) < 32 or ord(character) == 127 for character in credential_ref_id)
        ):
            raise _GitFailedError(GIT_INVALID_TEXT)

        _reject_symlinks(workspace, parsed_path)
        target = workspace / parsed_path.value
        if operation == "clone":
            replay = _clone_replay(data_path, tool_use_id, parsed_path.value, origin_url, credential_ref_id, target)
            if replay is not None:
                completed = True
                _audit(app_id, runtime_role, result_path, operation, accepted=True)
                yield _result(replay, is_error=False)
                return
            if target.exists() or target.is_symlink():
                raise _GitFailedError(DEST_OCCUPIED_TEXT)
            await _run_sync_to_completion(None, _reserve_disk, data_path, limits, disk_free or _disk_free)
        else:
            # Binding is checked before repository config or any network command.
            load_binding(data_path, parsed_path.value, origin_url, credential_ref_id)

        _acquire_operation_lock(data_path, parsed_path.value, tool_use_id)
        operation_acquired = True
        _acquire_lock(data_path, parsed_path.value, tool_use_id)
        lock_acquired = True
        yield _progress(0)

        if operation == "clone":
            staging = _staging_dir(data_path, tool_use_id, parsed_path.value)
            if staging.exists() or staging.is_symlink():
                if staging.is_symlink():
                    raise _GitFailedError(GIT_INVALID_TEXT)
                await _run_sync_to_completion(None, shutil.rmtree, staging)
            staging.mkdir(parents=True)

        if auth_type == "ssh_key":
            cleanup_expired_ssh_auth()
        async with temporary_git_auth(
            data_path,
            auth,
            proxy_url,
            url=origin_url,
        ) as git_auth:

            async def perform() -> str:
                nonlocal binding_written, landed
                if auth_type == "ssh_key":
                    await _validate_ssh_private_key(runner, git_auth, limits)
                if operation == "clone":
                    assert staging is not None
                    files, size, head = await _clone(
                        runner,
                        git_auth,
                        limits,
                        staging,
                        origin_url,
                        ref,
                    )
                    if container_uid is not None:
                        # Parent directories must be writable too when dest is nested.
                        # Finish ownership before binding/landing so failure leaves no repository.
                        _ensure_dir(target.parent, created, workspace)
                        await _run_sync_to_completion(
                            None,
                            _chown_clone_output,
                            staging / "repository",
                            created,
                            container_uid,
                        )
                    write_binding(data_path, parsed_path.value, origin_url, credential_ref_id)
                    binding_written = True
                    _land_clone(staging, target, workspace, parsed_path, created, container_uid)
                    landed = True
                    text = _clone_text(parsed_path.value, files, size, head)
                    _write_clone_record(data_path, tool_use_id, parsed_path.value, origin_url, credential_ref_id, text)
                    return text
                remote_started = False

                def mark_remote_started() -> None:
                    nonlocal remote_started
                    remote_started = True

                remote_operation = _remote_operation(
                    runner,
                    git_auth,
                    limits,
                    data_path,
                    parsed_path.value,
                    origin_url,
                    credential_ref_id,
                    target,
                    operation,
                    branch,
                    allow_push,
                    on_remote_start=mark_remote_started,
                )
                if container_uid is None or operation not in {"fetch", "pull"}:
                    return await remote_operation
                try:
                    text = await remote_operation
                except BaseException as operation_error:
                    if not remote_started:
                        raise
                    try:
                        # Fetch/pull may have written objects or refs before failing.
                        await _run_sync_to_completion(None, chown_tree, target, container_uid)
                    except asyncio.CancelledError:
                        raise
                    except OSError as handoff_error:
                        if isinstance(operation_error, asyncio.CancelledError):
                            logger.exception(
                                "workspace git ownership handoff failed after cancellation dest=%s operation=%s",
                                result_path,
                                operation,
                            )
                        else:
                            raise handoff_error from operation_error
                    raise
                # The root Node writes new objects/refs; return them to the Runner UID.
                await _run_sync_to_completion(None, chown_tree, target, container_uid)
                return text

            pending = asyncio.create_task(perform())
            try:
                while True:
                    done, _ = await asyncio.wait({pending}, timeout=_KEEPALIVE_SECONDS)
                    if pending in done:
                        text = pending.result()
                        break
                    yield _progress(_current_size(staging, target, operation))
            except BaseException:
                await _cancel_and_drain(pending)
                raise

        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError
        completed = True
        _audit(app_id, runtime_role, result_path, operation, accepted=True)
        yield _result(text, is_error=False)
    except (asyncio.CancelledError, GeneratorExit):
        if not completed:
            if landed:
                await _run_sync_to_completion(None, shutil.rmtree, workspace / result_path, ignore_errors=True)
            await _run_sync_to_completion(None, _rollback, created)
            _audit(app_id, runtime_role, result_path, operation, accepted=False)
        raise
    except (_ImportFailedError, _GitFailedError) as failure:
        if landed:
            await _run_sync_to_completion(None, shutil.rmtree, workspace / result_path, ignore_errors=True)
        await _run_sync_to_completion(None, _rollback, created)
        _audit(app_id, runtime_role, result_path, operation, accepted=False)
        yield _result(failure.text, is_error=True)
    except GitRepositoryQuotaError:
        if landed:
            await _run_sync_to_completion(None, shutil.rmtree, workspace / result_path, ignore_errors=True)
        await _run_sync_to_completion(None, _rollback, created)
        _audit(app_id, runtime_role, result_path, operation, accepted=False)
        yield _result(GIT_TOO_LARGE_TEXT, is_error=True)
    except (GitValidationError, GitAuthError):
        await _run_sync_to_completion(None, _rollback, created)
        _audit(app_id, runtime_role, result_path, operation, accepted=False)
        yield _result(GIT_INVALID_TEXT, is_error=True)
    except (GitRepositoryError, UnicodeError):
        await _run_sync_to_completion(None, _rollback, created)
        _audit(app_id, runtime_role, result_path, operation, accepted=False)
        yield _result(GIT_REPOSITORY_MISMATCH_TEXT, is_error=True)
    except (GitCommandError, TimeoutError, OSError) as failure:
        if landed:
            await _run_sync_to_completion(None, shutil.rmtree, workspace / result_path, ignore_errors=True)
        await _run_sync_to_completion(None, _rollback, created)
        _audit(app_id, runtime_role, result_path, operation, accepted=False)
        text = GIT_INCOMPLETE_TEXT
        if isinstance(failure, GitCommandError):
            logger.warning(
                "workspace git command failed app_id=%s runtime_role=%s dest=%s operation=%s returncode=%s reason=%s",
                app_id,
                runtime_role,
                result_path,
                operation,
                failure.returncode,
                failure.reason,
            )
            is_ssh_origin = origin_url.startswith("ssh://")
            if failure.reason == "authentication_failed":
                text = GIT_SSH_AUTH_FAILED_TEXT if is_ssh_origin else GIT_AUTH_FAILED_TEXT
            elif failure.reason == "network_failed":
                text = GIT_NETWORK_FAILED_TEXT
            elif is_ssh_origin:
                if failure.reason == "ssh_authentication_failed":
                    text = GIT_SSH_AUTH_FAILED_TEXT
                elif failure.reason == "ssh_network_failed":
                    text = GIT_NETWORK_FAILED_TEXT
        yield _result(text, is_error=True)
    except Exception:
        # Do not log exception text: third-party errors can contain upstream data.
        logger.warning(
            "workspace git failed app_id=%s runtime_role=%s dest=%s operation=%s",
            app_id,
            runtime_role,
            result_path,
            operation if isinstance(operation, str) else "invalid",
        )
        if landed:
            await _run_sync_to_completion(None, shutil.rmtree, workspace / result_path, ignore_errors=True)
        await _run_sync_to_completion(None, _rollback, created)
        _audit(app_id, runtime_role, result_path, operation, accepted=False)
        yield _result(GIT_INCOMPLETE_TEXT, is_error=True)
    finally:
        cleanup_cancelled = False
        if staging is not None:
            try:
                await _run_sync_to_completion(None, shutil.rmtree, staging, ignore_errors=True)
            except asyncio.CancelledError:
                cleanup_cancelled = True
        if lock_acquired:
            _release_lock(data_path, result_path, tool_use_id)
        if operation_acquired:
            _release_operation_lock(data_path, result_path, tool_use_id)
        if not completed and binding_written:
            remove_binding(data_path, result_path)
        if not completed and operation == "clone":
            _clone_record_path(data_path, tool_use_id, result_path).unlink(missing_ok=True)
        if cleanup_cancelled:
            raise asyncio.CancelledError


class _GitFailedError(Exception):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


def _validate_operation(
    operation, remote, url, ref, branch, allow_push, auth_type
) -> tuple[str, str, str | None, str | None]:
    if (
        not isinstance(operation, str)
        or operation not in _OPERATIONS
        or remote != "origin"
        or not isinstance(allow_push, bool)
    ):
        raise _GitFailedError(GIT_INVALID_TEXT)
    origin_url = validate_ssh_repository_url(url) if auth_type == "ssh_key" else validate_repository_url(url)
    if operation == "clone":
        if branch is not None:
            raise _GitFailedError(GIT_INVALID_TEXT)
        return operation, origin_url, validate_ref(ref), None
    if ref is not None:
        raise _GitFailedError(GIT_INVALID_TEXT)
    if operation == "push":
        if branch is None:
            raise _GitFailedError(GIT_INVALID_TEXT)
        return operation, origin_url, None, validate_branch(branch)
    if branch is not None:
        raise _GitFailedError(GIT_INVALID_TEXT)
    return operation, origin_url, None, None


def _validate_auth(auth: Mapping[str, str]) -> str:
    if not isinstance(auth, Mapping):
        raise _GitFailedError(GIT_INVALID_TEXT)
    auth_type = auth.get("type")
    if auth_type == "basic":
        if set(auth) != {"type", "username", "secret"}:
            raise _GitFailedError(GIT_INVALID_TEXT)
        for key in ("username", "secret"):
            value = auth.get(key)
            if not isinstance(value, str) or not value or "\x00" in value:
                raise _GitFailedError(GIT_INVALID_TEXT)
        return auth_type
    if auth_type == "ssh_key":
        if set(auth) != {"type", "private_key"} or not isinstance(auth.get("private_key"), str):
            raise _GitFailedError(GIT_INVALID_TEXT)
        return auth_type
    raise _GitFailedError(GIT_INVALID_TEXT)


async def _validate_ssh_private_key(runner: GitCommandRunner, auth: GitAuth, limits: ImportLimits) -> None:
    try:
        # Deliberately bypass _run_with_progress: ssh-keygen must not receive Git -c args.
        await runner.run(
            list(auth.validate_argv),
            env=auth.env,
            idle_seconds=min(limits.idle_seconds, 20),
        )
    except (GitCommandTimeoutError, TimeoutError):
        raise
    except Exception:
        raise _GitFailedError(GIT_SSH_AUTH_FAILED_TEXT) from None


async def _clone(
    runner: GitCommandRunner,
    auth: GitAuth,
    limits: ImportLimits,
    staging: Path,
    url: str,
    ref: str | None,
) -> tuple[int, int, str]:
    clone_repo = staging / "repository"

    def check_quota() -> None:
        if clone_repo.exists():
            repository_usage(clone_repo, limits, require_git=False)

    await _run_with_progress(
        runner,
        clone_argv(url, clone_repo, ref=ref),
        auth,
        limits,
        check_quota,
    )
    if ref is not None:
        try:
            await _run_with_progress(runner, checkout_argv(clone_repo, ref), auth, limits, check_quota)
        except GitCommandError as error:
            if isinstance(error, GitCommandTimeoutError):
                raise
            local_branch = None
            if ref.startswith("refs/heads/"):
                local_branch = ref.removeprefix("refs/heads/")
            elif not ref.startswith("refs/"):
                local_branch = ref
            if local_branch is None:
                raise
            remote_ref = f"refs/remotes/origin/{local_branch}"
            await _run_with_progress(
                runner,
                checkout_branch_argv(clone_repo, local_branch, remote_ref),
                auth,
                limits,
                check_quota,
            )
    await _guard(runner, clone_repo, url, auth, limits)
    head = await _head(runner, clone_repo, auth, limits)
    files, size = repository_usage(clone_repo, limits)
    return files, size, head


async def _remote_operation(
    runner: GitCommandRunner,
    auth: GitAuth,
    limits: ImportLimits,
    data_path: Path,
    path: str,
    url: str,
    credential_ref_id: str,
    repo: Path,
    operation: str,
    branch: str | None,
    allow_push: bool,
    *,
    on_remote_start: Callable[[], None] | None = None,
) -> str:
    load_binding(data_path, path, url, credential_ref_id)
    if operation == "push" and not allow_push:
        raise _GitFailedError(GIT_DENIED_TEXT)
    await _guard(runner, repo, url, auth, limits)
    lines = [path, f"operation={operation}", "result=success"]
    if operation == "fetch":
        before = await _refs_snapshot(runner, repo, auth, limits)
        if on_remote_start is not None:
            on_remote_start()
        await _run_with_progress(runner, fetch_argv(repo), auth, limits)
        after = await _refs_snapshot(runner, repo, auth, limits)
        updated = sum(after.get(ref) != before.get(ref) for ref in before.keys() | after.keys())
        lines.append(f"updated_refs={updated}")
    elif operation == "pull":
        status = await _run_with_progress(runner, status_argv(repo), auth, limits, emit_progress=False)
        if status.stdout:
            raise _GitFailedError(GIT_INCOMPLETE_TEXT)
        if on_remote_start is not None:
            on_remote_start()
        await _run_with_progress(runner, pull_argv(repo), auth, limits)
        lines.append(f"head={await _head(runner, repo, auth, limits)}")
    elif operation == "ls_remote":
        listed = await _run_with_progress(runner, ls_remote_argv(repo), auth, limits, emit_progress=False)
        refs, truncated = parse_refs_stdout(listed)
        lines.extend((f"refs={len(refs)}", f"truncated={str(truncated).lower()}", *refs))
    else:
        assert operation == "push"
        assert branch is not None
        await _run_with_progress(runner, check_branch_argv(branch), auth, limits, emit_progress=False)
        await _run_with_progress(runner, push_argv(repo, branch), auth, limits)
        lines.append(f"branch={branch}")
    repository_usage(repo, limits)
    return "\n".join(lines)


async def _guard(
    runner: GitCommandRunner,
    repo: Path,
    expected_origin: str,
    auth: GitAuth,
    limits: ImportLimits,
) -> None:
    origin = ""

    async def capture_origin(argv: list[str]) -> GitCommandResult:
        nonlocal origin
        result = await _run_with_progress(runner, argv, auth, limits, emit_progress=False)
        if "--get-all" in argv and "remote.origin.url" in argv:
            values = result.stdout.decode("utf-8", "strict").splitlines()
            if len(values) == 1:
                origin = values[0]
        return result

    await validate_repository(repo, capture_origin, limits)
    if origin != expected_origin:
        raise GitRepositoryError


async def _head(runner: GitCommandRunner, repo: Path, auth: GitAuth, limits: ImportLimits) -> str:
    result = await _run_with_progress(runner, local_argv(repo, "rev-parse", "HEAD"), auth, limits, emit_progress=False)
    head = result.stdout.decode("ascii").strip()
    if re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", head) is None:
        raise GitRepositoryError
    return head.lower()


async def _refs_snapshot(runner: GitCommandRunner, repo: Path, auth: GitAuth, limits: ImportLimits) -> dict[str, str]:
    result = await _run_with_progress(
        runner,
        local_argv(
            repo,
            "for-each-ref",
            "--format=%(objectname) %(refname)",
            "refs/remotes/origin",
            "refs/tags",
        ),
        auth,
        limits,
        emit_progress=False,
    )
    snapshot: dict[str, str] = {}
    if result.stdout_truncated:
        raise GitRepositoryError
    for line in result.stdout.decode("utf-8", "strict").splitlines():
        object_name, separator, ref = line.partition(" ")
        if not separator or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", object_name) is None:
            raise GitRepositoryError
        snapshot[ref] = object_name
    return snapshot


async def _run_with_progress(
    runner: GitCommandRunner,
    argv: list[str],
    auth: GitAuth,
    limits: ImportLimits,
    poll: Callable[[], None] | None = None,
    *,
    emit_progress: bool = True,
) -> GitCommandResult:
    del emit_progress  # The outer operation loop owns all NDJSON progress frames.
    configured = [argv[0]]
    for item in auth.config:
        configured.extend(("-c", item))
    configured.extend(argv[1:])
    return await runner.run(
        configured,
        env=auth.env,
        idle_seconds=limits.idle_seconds,
        poll=poll,
    )


async def _cancel_and_drain(task: asyncio.Task[Any]) -> None:
    task.cancel()
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            continue
        except BaseException:
            break
    try:
        task.result()
    except BaseException:
        return


def _current_size(staging: Path | None, target: Path, operation: str) -> int:
    try:
        if operation == "clone":
            if staging is None or not (staging / "repository").exists():
                return 0
            return repository_usage(staging / "repository", require_git=False)[1]
        return repository_usage(target)[1]
    except (GitRepositoryError, OSError):
        return 0


def _chown_clone_output(repository: Path, created: list[Path], container_uid: int) -> None:
    chown_tree(repository, container_uid)
    chown_paths(created, container_uid)


def _land_clone(
    staging: Path,
    target: Path,
    workspace: Path,
    parsed_path: WorkspacePath,
    created: list[Path],
    container_uid: int | None = None,
) -> None:
    _reject_symlinks(workspace, parsed_path)
    if target.exists() or target.is_symlink():
        raise _GitFailedError(DEST_OCCUPIED_TEXT)
    _ensure_dir(target.parent, created, workspace, container_uid=container_uid)
    parent_fd = _open_parent_directory(target.parent, workspace)
    try:
        if container_uid is not None:
            os.fchown(parent_fd, container_uid, container_uid)
        os.rename(staging / "repository", target.name, dst_dir_fd=parent_fd)
    except FileExistsError as error:
        raise _GitFailedError(DEST_OCCUPIED_TEXT) from error
    finally:
        os.close(parent_fd)


def _clone_text(path: str, files: int, size: int, head: str) -> str:
    return f"{path}\noperation=clone\nresult=success\nfiles={files}\nbytes={size}\nhead={head}"


def _clone_record_path(data_path: Path, tool_use_id: str, path: str) -> Path:
    import hashlib

    digest = hashlib.sha256(path.encode()).hexdigest()
    return data_path / "import-results" / "git-operations" / f"{tool_use_id}-{digest}.json"


def _write_clone_record(data_path, tool_use_id, path, origin_url, credential_ref_id, text) -> None:
    destination = _clone_record_path(data_path, tool_use_id, path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{destination.name}.", dir=destination.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(
                {
                    "path": path,
                    "origin_url": origin_url,
                    "credential_ref_id": credential_ref_id,
                    "result": text,
                },
                handle,
                separators=(",", ":"),
            )
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def _clone_replay(data_path, tool_use_id, path, origin_url, credential_ref_id, target: Path) -> str | None:
    try:
        value = json.loads(_clone_record_path(data_path, tool_use_id, path).read_text())
    except (OSError, json.JSONDecodeError, LookupError):
        return None
    if not target.is_dir() or not (target / ".git").is_dir():
        return None
    if (
        not isinstance(value, dict)
        or value.get("path") != path
        or value.get("origin_url") != origin_url
        or value.get("credential_ref_id") != credential_ref_id
        or not isinstance(value.get("result"), str)
    ):
        return None
    # A replay is an NDJSON fast path, not a bypass of binding or symlink guards.
    load_binding(data_path, path, origin_url, credential_ref_id)
    repository_usage(target)
    return value["result"]


def _progress(size: int) -> dict[str, Any]:
    return {"type": "progress", "bytes_written": size, "bytes_total": None}


def _result(text: str, *, is_error: bool) -> dict[str, Any]:
    return {"type": "result", "content": [{"type": "text", "text": text}], "is_error": is_error}


def _audit(app_id: str, runtime_role: str, path: str, operation: str, *, accepted: bool) -> None:
    logger.info(
        "workspace git app_id=%s runtime_role=%s dest=%s operation=%s result=%s",
        app_id,
        runtime_role,
        path,
        operation if isinstance(operation, str) else "invalid",
        "accepted" if accepted else "rejected",
    )
