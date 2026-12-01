"""Download one workspace import on the node and land it only after the body is complete.

Bytes stay in ``{data_path}/import-staging`` until the download finishes. The role
workspace is untouched until then. The caller streams each yielded event as NDJSON.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import io
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import stat
import tarfile
import tempfile
import threading
import zipfile
from collections.abc import Awaitable, Callable, Iterable, Mapping
from concurrent.futures import Executor
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Protocol
from urllib.parse import urlsplit, urlunsplit

import httpcore
import httpx

from core.agent_sdk.application.workspace.contracts import WorkspacePath
from core.agent_sdk.application.workspace.errors import WorkspaceInvalidPath, WorkspaceRootOperationForbidden
from core.agent_sdk.node.workspace.ownership import chown_directory

logger = logging.getLogger(__name__)

URL_REJECTED_TEXT = "下载地址被拒绝"
IMPORT_INVALID_TEXT = "导入参数无效"
IMPORT_INCOMPLETE_TEXT = "导入未完成"
DEST_OCCUPIED_TEXT = "目标路径已有文件"
IMPORT_IN_PROGRESS_TEXT = "导入仍在进行"
IMPORT_TOO_LARGE_TEXT = "导入超出上限"

_MIB = 1024 * 1024
_READ_SIZE = 64 * 1024
_COMMIT_KEEPALIVE_SECONDS = 1.0
_TOOL_USE_ID = r"^[A-Za-z0-9_-]{1,255}$"
# Serializes only directory/file creation metadata and rollback. File contents
# are copied outside this lock, so independent imports still read/write in parallel.
_WORKSPACE_MUTATION_LOCK = threading.RLock()


@dataclass(frozen=True)
class ImportLimits:
    max_archive_bytes: int
    max_extracted_bytes: int
    max_files: int
    idle_seconds: float
    disk_min_free_bytes: int


class DownloadBody(Protocol):
    status: int
    headers: Mapping[str, str]

    async def read(self, size: int) -> bytes: ...

    async def close(self) -> None: ...


class _ImportFailedError(Exception):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


class _ImportCancelledError(Exception):
    """Cooperative cancellation observed inside the file-worker thread."""


async def _run_sync[T](executor: Executor | None, function: Callable[..., T], /, *args: Any, **kwargs: Any) -> T:
    """Run blocking filesystem work without occupying the Node event-loop thread."""
    call = functools.partial(function, *args, **kwargs)
    if executor is None:
        return await asyncio.to_thread(call)
    return await asyncio.get_running_loop().run_in_executor(executor, call)


async def _drain_worker(task: asyncio.Task[Any]) -> bool:
    """Wait for a worker despite caller cancellation; return whether it was cancelled.

    Staging must never be removed while the worker can still read its payload or
    write into the workspace. Exceptions are consumed by the normal error path.
    """
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    try:
        task.result()
    except _ImportCancelledError:
        return cancelled
    except Exception:
        logger.debug("Workspace import worker failed while handling cancellation", exc_info=True)
    return cancelled


async def _run_sync_to_completion[T](
    executor: Executor | None, function: Callable[..., T], /, *args: Any, **kwargs: Any
) -> T:
    """Finish a filesystem mutation before propagating any caller cancellation."""
    task = asyncio.create_task(_run_sync(executor, function, *args, **kwargs))
    cancelled = await _drain_worker(task)
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


def _raise_if_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise _ImportCancelledError


def limits_from_platform_config(config: Mapping[str, Any] | None) -> ImportLimits:
    """Quotas pushed by the console. Missing or unusable values fall back to the product defaults."""
    values = config or {}
    return ImportLimits(
        max_archive_bytes=_positive_int(values.get("workspace_import_max_archive_bytes"), 200 * _MIB),
        max_extracted_bytes=_positive_int(values.get("workspace_import_max_extracted_bytes"), 500 * _MIB),
        max_files=_positive_int(values.get("workspace_import_max_files"), 20_000),
        idle_seconds=float(_positive_int(values.get("workspace_import_idle_seconds"), 60)),
        disk_min_free_bytes=int(_non_negative_float(values.get("disk_min_free_gb"), 5.0) * 1024**3),
    )


def proxy_url_from_platform_config(config: Mapping[str, Any] | None) -> str | None:
    values = config or {}
    for key in ("ssrf_proxy_https_url", "ssrf_proxy_http_url"):
        candidate = values.get(key)
        if isinstance(candidate, str) and candidate:
            return candidate
    return None


async def run_workspace_import(
    *,
    data_path: Path,
    url: str,
    dest: str,
    unpack: str,
    tool_use_id: str,
    proxy_url: str | None,
    limits: ImportLimits,
    serving: bool = True,
    app_id: str = "",
    runtime_role: str = "",
    resolver: Callable[[str], list[str]] | None = None,
    fetcher: Callable[[str, str, float, list[str]], Awaitable[DownloadBody]] | None = None,
    disk_free: Callable[[Path], int] | None = None,
    commit_executor: Executor | None = None,
    container_uid: int | None = None,
):
    """Yield progress events, then one result event. Clean staging on every exit."""
    acquired = False
    operation_acquired = False
    dest_lock = ""
    staging: Path | None = None
    created: list[Path] = []
    result_dest = ""
    completed = False
    record_written = False
    try:
        if not serving:
            raise _ImportFailedError(IMPORT_INCOMPLETE_TEXT)
        parsed_dest = _require_dest(dest)
        result_dest = parsed_dest.value
        _require_tool_use_id(tool_use_id)
        mode = _require_unpack(unpack)
        if not proxy_url:
            raise _ImportFailedError(URL_REJECTED_TEXT)
        workspace = data_path / "workspace"
        _reject_symlinks(workspace, parsed_dest)
        replay = _replay(data_path, tool_use_id, parsed_dest.value, workspace)
        if replay is not None:
            completed = True
            _audit(app_id, runtime_role, parsed_dest.value, accepted=True)
            yield _result(replay, is_error=False)
            return
        if _dest_occupied(workspace, parsed_dest):
            raise _ImportFailedError(DEST_OCCUPIED_TEXT)
        # Only long commits use the bounded pool. Short download/reserve work
        # stays on asyncio's pool so commit saturation cannot suppress progress.
        await _run_sync(None, _reserve_disk, data_path, limits, disk_free or _disk_free)
        dest_lock = parsed_dest.value
        _acquire_operation_lock(data_path, dest_lock, tool_use_id)
        operation_acquired = True
        _acquire_lock(data_path, dest_lock, tool_use_id)
        acquired = True
        yield {"type": "progress", "bytes_written": 0, "bytes_total": None}
        host = _http_host(url)
        addresses = await _resolve_download_host(host, resolver or _resolve_host)
        staging = _staging_dir(data_path, tool_use_id, parsed_dest.value)
        if staging.exists():
            await _run_sync_to_completion(None, shutil.rmtree, staging)
        staging.mkdir(parents=True)
        payload = staging / "payload"
        download = await (fetcher or _proxy_download)(url, proxy_url, limits.idle_seconds, addresses)
        try:
            total = _content_length(download.headers)
            if total is not None and total > limits.max_archive_bytes:
                raise _ImportFailedError(IMPORT_TOO_LARGE_TEXT)
            if 300 <= download.status < 400:
                raise _ImportFailedError(URL_REJECTED_TEXT)
            if download.status != 200:
                raise _ImportFailedError(IMPORT_INCOMPLETE_TEXT)
            written = 0
            with payload.open("wb") as handle:
                while True:
                    chunk = await asyncio.wait_for(download.read(_READ_SIZE), timeout=limits.idle_seconds)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > limits.max_archive_bytes:
                        raise _ImportFailedError(IMPORT_TOO_LARGE_TEXT)
                    await _run_sync_to_completion(None, handle.write, chunk)
                    yield {"type": "progress", "bytes_written": written, "bytes_total": total}
        except BaseException:
            # Never replace an in-flight cancellation/GeneratorExit with a
            # secondary close failure: doing so can turn Stop into an ordinary
            # tool result, or attempt to yield while the generator is closing.
            try:
                await download.close()
            except Exception:
                logger.debug("Workspace download close failed while handling another exception", exc_info=True)
            raise
        else:
            await download.close()

        # _commit owns `created` and every workspace mutation until the worker
        # exits. The event loop only emits keepalives; on cancellation it first
        # signals the worker and drains it, so finally can never delete staging
        # from underneath an active archive read or file write.
        commit_cancel = threading.Event()
        commit_task = asyncio.create_task(
            _run_sync(
                commit_executor,
                _commit,
                data_path,
                workspace,
                parsed_dest,
                payload,
                mode,
                limits,
                created,
                cancel_event=commit_cancel,
                container_uid=container_uid,
            )
        )
        try:
            while True:
                done, _ = await asyncio.wait({commit_task}, timeout=_COMMIT_KEEPALIVE_SECONDS)
                if commit_task in done:
                    files, landed = commit_task.result()
                    break
                # Repeating the final download position keeps the Runner's 60s
                # per-read timeout alive without changing the progress protocol.
                yield {"type": "progress", "bytes_written": written, "bytes_total": total}
        except (asyncio.CancelledError, GeneratorExit):
            commit_cancel.set()
            await _drain_worker(commit_task)
            raise

        _write_record(data_path, tool_use_id, parsed_dest.value, files, landed)
        record_written = True
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise asyncio.CancelledError
        completed = True
        text = f"{parsed_dest.value}\nfiles={files}\nbytes={landed}"
        _audit(app_id, runtime_role, parsed_dest.value, accepted=True)
        yield _result(text, is_error=False)
    except (asyncio.CancelledError, GeneratorExit):
        if not completed:
            await _run_sync_to_completion(None, _rollback, created)
            _audit(app_id, runtime_role, result_dest, accepted=False)
        raise
    except _ImportFailedError as failure:
        await _run_sync_to_completion(None, _rollback, created)
        _audit(app_id, runtime_role, result_dest, accepted=False)
        yield _result(failure.text, is_error=True)
    except TimeoutError:
        await _run_sync_to_completion(None, _rollback, created)
        _audit(app_id, runtime_role, result_dest, accepted=False)
        yield _result(IMPORT_INCOMPLETE_TEXT, is_error=True)
    except Exception:
        logger.warning("workspace import failed app_id=%s dest=%s", app_id, result_dest, exc_info=True)
        await _run_sync_to_completion(None, _rollback, created)
        _audit(app_id, runtime_role, result_dest, accepted=False)
        yield _result(IMPORT_INCOMPLETE_TEXT, is_error=True)
    finally:
        cleanup_cancelled = False
        if staging is not None:
            try:
                await _run_sync_to_completion(None, shutil.rmtree, staging, ignore_errors=True)
            except asyncio.CancelledError:
                # Release both locks before propagating a cancellation that
                # arrived while the final staging cleanup was in flight.
                cleanup_cancelled = True
        if acquired:
            _release_lock(data_path, dest_lock, tool_use_id)
        if operation_acquired:
            _release_operation_lock(data_path, dest_lock, tool_use_id)
        if not completed and record_written:
            _record_path(data_path, tool_use_id, result_dest).unlink(missing_ok=True)
        if cleanup_cancelled:
            raise asyncio.CancelledError


def _positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _non_negative_float(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


def _require_dest(dest: str) -> WorkspacePath:
    try:
        return WorkspacePath.parse(dest)
    except (WorkspaceInvalidPath, WorkspaceRootOperationForbidden) as error:
        raise _ImportFailedError(IMPORT_INVALID_TEXT) from error


def _require_tool_use_id(tool_use_id: str) -> None:
    if not isinstance(tool_use_id, str) or re.fullmatch(_TOOL_USE_ID, tool_use_id) is None:
        raise _ImportFailedError(IMPORT_INVALID_TEXT)


def _require_unpack(unpack: str) -> str:
    if unpack not in {"none", "zip", "tar"}:
        raise _ImportFailedError(IMPORT_INVALID_TEXT)
    return unpack


def _reject_symlinks(workspace: Path, dest: WorkspacePath) -> None:
    current = workspace
    if current.is_symlink():
        raise _ImportFailedError(IMPORT_INVALID_TEXT)
    for part in dest.parts:
        current = current / part
        if current.is_symlink():
            raise _ImportFailedError(IMPORT_INVALID_TEXT)
        if not current.exists():
            return


def _dest_occupied(workspace: Path, dest: WorkspacePath) -> bool:
    return (workspace / dest.value).exists()


def _replay(data_path: Path, tool_use_id: str, dest: str, workspace: Path) -> str | None:
    record = _record_path(data_path, tool_use_id, dest)
    if not record.is_file():
        return None
    try:
        saved = json.loads(record.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(saved, dict) or saved.get("dest") != dest:
        return None
    if not (workspace / dest).exists():
        return None
    files = saved.get("files")
    landed = saved.get("bytes")
    if not isinstance(files, int) or not isinstance(landed, int):
        return None
    return f"{dest}\nfiles={files}\nbytes={landed}"


def _reserve_disk(data_path: Path, limits: ImportLimits, disk_free: Callable[[Path], int]) -> None:
    anchor = data_path if data_path.exists() else data_path.parent
    free = disk_free(anchor)
    if free - limits.max_extracted_bytes < limits.disk_min_free_bytes:
        raise _ImportFailedError(IMPORT_TOO_LARGE_TEXT)


def _disk_free(path: Path) -> int:
    return shutil.disk_usage(path).free


def _http_host(url: str) -> str:
    try:
        parsed = urlsplit(url)
    except ValueError as error:
        raise _ImportFailedError(URL_REJECTED_TEXT) from error
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise _ImportFailedError(URL_REJECTED_TEXT)
    return parsed.hostname


async def _resolve_download_host(host: str, resolver: Callable[[str], list[str]]) -> list[str]:
    """Resolve and validate address syntax; destination network policy belongs to the mandatory egress proxy."""
    try:
        addresses = await asyncio.to_thread(resolver, host)
    except OSError as error:
        raise _ImportFailedError(URL_REJECTED_TEXT) from error
    if not addresses or any(_ip_address(address) is None for address in addresses):
        raise _ImportFailedError(URL_REJECTED_TEXT)
    return addresses


def _resolve_host(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _ip_address(address: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(address)
    except ValueError:
        return None


def _acquire_operation_lock(data_path: Path, dest: str, tool_use_id: str) -> None:
    path = _operation_lock_path(data_path, dest, tool_use_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError as error:
        raise _ImportFailedError(IMPORT_IN_PROGRESS_TEXT) from error
    with os.fdopen(fd, "w"):
        pass


def _acquire_lock(data_path: Path, dest: str, tool_use_id: str) -> None:
    path = _lock_path(data_path, dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError as error:
        try:
            owner = path.read_text()
        except OSError:
            owner = ""
        if owner != tool_use_id:
            raise _ImportFailedError(IMPORT_IN_PROGRESS_TEXT) from error
        # The operation lock excludes concurrent calls with this ID and destination.
    else:
        with os.fdopen(fd, "w") as handle:
            handle.write(tool_use_id)


def _release_lock(data_path: Path, dest: str, tool_use_id: str) -> None:
    if not dest:
        return
    lock = _lock_path(data_path, dest)
    try:
        owner = lock.read_text()
    except OSError:
        owner = ""
    if owner == tool_use_id:
        lock.unlink(missing_ok=True)


def _release_operation_lock(data_path: Path, dest: str, tool_use_id: str) -> None:
    _operation_lock_path(data_path, dest, tool_use_id).unlink(missing_ok=True)


def _operation_lock_path(data_path: Path, dest: str, tool_use_id: str) -> Path:
    digest = hashlib.sha256(dest.encode()).hexdigest()
    return data_path / "import-results" / "operations" / f"{tool_use_id}-{digest}"


def _lock_path(data_path: Path, dest: str) -> Path:
    digest = hashlib.sha256(dest.encode()).hexdigest()
    return data_path / "import-results" / "locks" / digest


def _operation_key(dest: str) -> str:
    return hashlib.sha256(dest.encode()).hexdigest()


def _staging_dir(data_path: Path, tool_use_id: str, dest: str) -> Path:
    return data_path / "import-staging" / f"{tool_use_id}-{_operation_key(dest)}"


def _record_path(data_path: Path, tool_use_id: str, dest: str) -> Path:
    return data_path / "import-results" / f"{tool_use_id}-{_operation_key(dest)}.json"


def _write_record(data_path: Path, tool_use_id: str, dest: str, files: int, landed: int) -> None:
    path = _record_path(data_path, tool_use_id, dest)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"dest": dest, "files": files, "bytes": landed}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _content_length(headers: Mapping[str, str]) -> int | None:
    raw = headers.get("Content-Length", headers.get("content-length"))
    if raw is None:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _commit(
    data_path: Path,
    workspace: Path,
    dest: WorkspacePath,
    payload: Path,
    unpack: str,
    limits: ImportLimits,
    created: list[Path],
    *,
    cancel_event: threading.Event | None = None,
    container_uid: int | None = None,
) -> tuple[int, int]:
    _raise_if_cancelled(cancel_event)
    if unpack == "none":
        with payload.open("rb") as source:
            size = _copy_new_file(
                workspace / dest.value,
                source,
                created,
                data_path,
                budget=limits.max_extracted_bytes,
                cancel_event=cancel_event,
                container_uid=container_uid,
            )
        return 1, size
    try:
        if unpack == "zip":
            return _unpack_zip(
                data_path,
                workspace,
                dest,
                payload,
                limits,
                created,
                cancel_event=cancel_event,
                container_uid=container_uid,
            )
        return _unpack_tar(
            data_path,
            workspace,
            dest,
            payload,
            limits,
            created,
            cancel_event=cancel_event,
            container_uid=container_uid,
        )
    except _NotAnArchiveError:
        with payload.open("rb") as source:
            size = _copy_new_file(
                workspace / dest.value,
                source,
                created,
                data_path,
                budget=limits.max_extracted_bytes,
                cancel_event=cancel_event,
                container_uid=container_uid,
            )
        return 1, size


class _NotAnArchiveError(Exception):
    pass


def _unpack_zip(
    data_path: Path,
    workspace: Path,
    dest: WorkspacePath,
    payload: Path,
    limits: ImportLimits,
    created: list[Path],
    *,
    cancel_event: threading.Event | None = None,
    container_uid: int | None = None,
) -> tuple[int, int]:
    try:
        archive = zipfile.ZipFile(payload)
    except zipfile.BadZipFile as error:
        raise _NotAnArchiveError from error
    files = 0
    landed = 0
    actual_bytes = 0
    with archive:
        for info in archive.infolist():
            _raise_if_cancelled(cancel_event)
            if _zip_is_symlink(info):
                raise _ImportFailedError(IMPORT_INVALID_TEXT)
            member = info.filename.rstrip("/")
            if not member:
                continue
            target = _member_path(dest, member)
            if info.is_dir():
                _ensure_dir(workspace / target.value, created, data_path, container_uid=container_uid)
                continue
            files, landed = _account(files, landed, info.file_size, limits)
            with archive.open(info) as source:
                actual_bytes += _copy_new_file(
                    workspace / target.value,
                    source,
                    created,
                    data_path,
                    budget=limits.max_extracted_bytes - actual_bytes,
                    cancel_event=cancel_event,
                    container_uid=container_uid,
                )
    return files, actual_bytes


def _unpack_tar(
    data_path: Path,
    workspace: Path,
    dest: WorkspacePath,
    payload: Path,
    limits: ImportLimits,
    created: list[Path],
    *,
    cancel_event: threading.Event | None = None,
    container_uid: int | None = None,
) -> tuple[int, int]:
    try:
        archive = tarfile.open(payload, "r:*")  # noqa: SIM115 - closed by the validated context below
    except tarfile.TarError as error:
        raise _NotAnArchiveError from error
    files = 0
    landed = 0
    actual_bytes = 0
    with archive:
        for member in archive.getmembers():
            _raise_if_cancelled(cancel_event)
            if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                raise _ImportFailedError(IMPORT_INVALID_TEXT)
            target = _member_path(dest, member.name)
            if member.isdir():
                _ensure_dir(workspace / target.value, created, data_path, container_uid=container_uid)
                continue
            files, landed = _account(files, landed, member.size, limits)
            extracted = archive.extractfile(member)
            if extracted is None:
                raise _ImportFailedError(IMPORT_INCOMPLETE_TEXT)
            with extracted:
                actual_bytes += _copy_new_file(
                    workspace / target.value,
                    extracted,
                    created,
                    data_path,
                    budget=limits.max_extracted_bytes - actual_bytes,
                    cancel_event=cancel_event,
                    container_uid=container_uid,
                )
    return files, actual_bytes


def _account(files: int, landed: int, size: int, limits: ImportLimits) -> tuple[int, int]:
    files += 1
    landed += size
    if files > limits.max_files or landed > limits.max_extracted_bytes:
        raise _ImportFailedError(IMPORT_TOO_LARGE_TEXT)
    return files, landed


def _member_path(dest: WorkspacePath, member: str) -> WorkspacePath:
    relative = member.replace("\\", "/")
    try:
        return WorkspacePath.parse(f"{dest.value}/{relative}")
    except (WorkspaceInvalidPath, WorkspaceRootOperationForbidden) as error:
        raise _ImportFailedError(IMPORT_INVALID_TEXT) from error


def _zip_is_symlink(info: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(info.external_attr >> 16)


def _open_parent_directory(path: Path, floor: Path) -> int:
    """Open every parent component without following symlinks.

    Checking a path and later opening it by name leaves a race where another
    process swaps a checked directory for a symlink. Holding directory fds keeps
    both the containment check and the subsequent file creation on the same
    directory chain.
    """
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd: int | None = None
    try:
        relative = path.relative_to(floor)
        fd = os.open(floor, flags)
        for component in relative.parts:
            next_fd = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except (OSError, ValueError) as error:
        if fd is not None:
            os.close(fd)
        raise _ImportFailedError(IMPORT_INVALID_TEXT) from error


def _copy_new_file(
    path: Path,
    source: IO[bytes],
    created: list[Path],
    floor: Path,
    budget: int | None = None,
    *,
    cancel_event: threading.Event | None = None,
    container_uid: int | None = None,
) -> int:
    """Copy one stream to a new file, refusing to write past ``budget`` bytes.

    ``budget`` bounds the *actual* bytes written, independent of any declared
    size in the archive header. A member whose real decompressed size exceeds the
    limit is rejected mid-write (the partially written file is rolled back by the
    caller), rather than only after the whole member has landed on disk.
    """
    _raise_if_cancelled(cancel_event)
    with _WORKSPACE_MUTATION_LOCK:
        # Keep parent creation and the O_EXCL file create atomic with respect to
        # another import's rollback. Once this file exists, an empty-parent rmdir
        # from that rollback cannot remove the directory underneath this writer.
        _ensure_dir(path.parent, created, floor, container_uid=container_uid)
        parent_fd = _open_parent_directory(path.parent, floor)
        try:
            try:
                fd = os.open(
                    path.name,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                    0o644,
                    dir_fd=parent_fd,
                )
            except FileExistsError as error:
                raise _ImportFailedError(DEST_OCCUPIED_TEXT) from error
            except OSError as error:
                raise _ImportFailedError(IMPORT_INCOMPLETE_TEXT) from error
        finally:
            os.close(parent_fd)
        created.append(path)
        try:
            if container_uid is not None:
                os.fchown(fd, container_uid, container_uid)
        except BaseException:
            os.close(fd)
            raise
    size = 0
    with os.fdopen(fd, "wb") as handle:
        while chunk := source.read(_READ_SIZE):
            _raise_if_cancelled(cancel_event)
            if budget is not None and size + len(chunk) > budget:
                raise _ImportFailedError(IMPORT_TOO_LARGE_TEXT)
            handle.write(chunk)
            size += len(chunk)
    return size


def _write_new_file(
    path: Path,
    content: bytes,
    created: list[Path],
    floor: Path,
    *,
    cancel_event: threading.Event | None = None,
    container_uid: int | None = None,
) -> int:
    return _copy_new_file(
        path,
        io.BytesIO(content),
        created,
        floor,
        cancel_event=cancel_event,
        container_uid=container_uid,
    )


def _ensure_dir(
    path: Path,
    created: list[Path],
    floor: Path,
    *,
    container_uid: int | None = None,
) -> None:
    with _WORKSPACE_MUTATION_LOCK:
        if path == floor:
            if path.is_symlink() or not path.is_dir():
                raise _ImportFailedError(IMPORT_INCOMPLETE_TEXT)
            return
        if path.is_symlink():
            raise _ImportFailedError(IMPORT_INVALID_TEXT)
        if path.is_dir():
            return
        if path.exists():
            raise _ImportFailedError(DEST_OCCUPIED_TEXT)
        _ensure_dir(path.parent, created, floor, container_uid=container_uid)
        try:
            path.mkdir()
        except FileExistsError:
            # Another process may not use our in-process mutation lock.
            if path.is_symlink():
                raise _ImportFailedError(IMPORT_INVALID_TEXT) from None
            if not path.is_dir():
                raise _ImportFailedError(DEST_OCCUPIED_TEXT) from None
        else:
            # Only directories created by this operation are rollback-owned.
            created.append(path)
            if container_uid is not None:
                chown_directory(path, container_uid)


def _rollback(created: list[Path]) -> None:
    with _WORKSPACE_MUTATION_LOCK:
        files = [path for path in created if path.is_symlink() or path.is_file()]
        directories = [path for path in created if path.is_dir() and not path.is_symlink()]
        for path in files:
            path.unlink(missing_ok=True)
        for path in sorted(directories, key=lambda item: len(item.parts), reverse=True):
            try:
                path.rmdir()
            except OSError:
                continue


def _result(text: str, *, is_error: bool) -> dict[str, Any]:
    return {"type": "result", "content": [{"type": "text", "text": text}], "is_error": is_error}


def _audit(app_id: str, runtime_role: str, dest: str, *, accepted: bool) -> None:
    logger.info(
        "workspace import app_id=%s runtime_role=%s dest=%s result=%s",
        app_id,
        runtime_role,
        dest,
        "accepted" if accepted else "rejected",
    )


def _pin_origin(url: str, address: str) -> tuple[str, str, str]:
    """Return a pinned URL plus the original Host header and TLS name."""
    parsed = urlsplit(url)
    hostname = parsed.hostname
    if hostname is None:
        raise _ImportFailedError(URL_REJECTED_TEXT)
    try:
        port = parsed.port
        pinned = f"[{address}]" if ipaddress.ip_address(address).version == 6 else address
    except ValueError as error:
        raise _ImportFailedError(URL_REJECTED_TEXT) from error
    userinfo, separator, _ = parsed.netloc.rpartition("@")
    credentials = f"{userinfo}{separator}" if separator else ""
    pinned_url = urlunsplit(
        (parsed.scheme, f"{credentials}{pinned}{f':{port}' if port is not None else ''}", parsed.path, parsed.query, "")
    )
    original = f"[{hostname}]" if ":" in hostname else hostname
    host_header = f"{original}{f':{port}' if port is not None else ''}"
    return pinned_url, host_header, hostname


class _OriginalSniStream(httpcore.AsyncNetworkStream):
    """Keep certificate verification/SNI on the hostname behind a pinned IP."""

    def __init__(self, stream: Any, address: str, hostname: str) -> None:
        self._stream = stream
        self._address = address
        self._hostname = hostname

    async def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return await self._stream.read(max_bytes, timeout=timeout)

    async def write(self, buffer: bytes, timeout: float | None = None) -> None:
        await self._stream.write(buffer, timeout=timeout)

    async def aclose(self) -> None:
        await self._stream.aclose()

    async def start_tls(
        self, ssl_context: Any, server_hostname: str | None = None, timeout: float | None = None
    ) -> _OriginalSniStream:
        # HTTPX's CONNECT tunnel passes the URL host (our pinned IP) to TLS.
        # Replace only that value; an HTTPS proxy's own TLS name is untouched.
        tls_name = self._hostname if server_hostname == self._address else server_hostname
        stream = await self._stream.start_tls(ssl_context, server_hostname=tls_name, timeout=timeout)
        return _OriginalSniStream(stream, self._address, self._hostname)

    def get_extra_info(self, info: str) -> Any:
        return self._stream.get_extra_info(info)


class _OriginalSniBackend(httpcore.AsyncNetworkBackend):
    def __init__(self, backend: Any, address: str, hostname: str) -> None:
        self._backend = backend
        self._address = address
        self._hostname = hostname

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> _OriginalSniStream:
        stream = await self._backend.connect_tcp(
            host, port, timeout=timeout, local_address=local_address, socket_options=socket_options
        )
        return _OriginalSniStream(stream, self._address, self._hostname)

    async def connect_unix_socket(
        self, path: str, timeout: float | None = None, socket_options: Iterable[Any] | None = None
    ) -> _OriginalSniStream:
        stream = await self._backend.connect_unix_socket(path, timeout=timeout, socket_options=socket_options)
        return _OriginalSniStream(stream, self._address, self._hostname)

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


class _PinnedProxyTransport(httpx.AsyncHTTPTransport):
    def __init__(self, proxy: str, address: str, hostname: str) -> None:
        super().__init__(proxy=proxy, trust_env=False)
        # HTTPX does not expose a network_backend argument on its transport.
        # Install it before the pool creates any connections; the wrapper makes
        # CONNECT use the pinned URL IP while TLS still verifies the real host.
        pool = self._pool
        pool._network_backend = _OriginalSniBackend(pool._network_backend, address, hostname)


async def _proxy_download(url: str, proxy: str, idle_seconds: float, addresses: list[str]) -> DownloadBody:
    pinned_url, host_header, hostname = _pin_origin(url, addresses[0])
    transport = _PinnedProxyTransport(proxy, addresses[0], hostname)
    timeout = httpx.Timeout(connect=30.0, read=idle_seconds, write=30.0, pool=30.0)
    client = httpx.AsyncClient(transport=transport, timeout=timeout, trust_env=False, follow_redirects=False)
    try:
        request = client.build_request(
            "GET",
            pinned_url,
            headers={"Accept-Encoding": "identity", "Host": host_header},
            extensions={"sni_hostname": hostname},
        )
        response = await client.send(request, stream=True)
    except BaseException:
        await client.aclose()
        raise
    return _HttpxBody(client, response)


class _HttpxBody:
    def __init__(self, client: httpx.AsyncClient, response: httpx.Response) -> None:
        self._client = client
        self._response = response
        self._chunks = response.aiter_raw()
        self._buffer = bytearray()
        self._eof = False
        self.status = response.status_code
        self.headers = response.headers

    async def read(self, size: int) -> bytes:
        while not self._buffer and not self._eof:
            try:
                self._buffer.extend(await anext(self._chunks))
            except StopAsyncIteration:
                self._eof = True
        chunk = bytes(self._buffer[:size])
        del self._buffer[:size]
        return chunk

    async def close(self) -> None:
        await self._response.aclose()
        await self._client.aclose()
