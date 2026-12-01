from __future__ import annotations

import asyncio
import functools
import io
import json
import tarfile
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from core.agent_sdk.node.workspace import url_import
from core.agent_sdk.node.workspace.url_import import ImportLimits, run_workspace_import


def async_test(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        asyncio.run(function(*args, **kwargs))

    return wrapper


class Body:
    status = 200
    headers = {}

    def __init__(self, chunks=(b"hello ", b"world"), *, pause: asyncio.Event | None = None) -> None:
        self.chunks = list(chunks)
        self.pause = pause
        self.closed = False

    async def read(self, size: int) -> bytes:
        if self.pause is not None:
            await self.pause.wait()
        return self.chunks.pop(0) if self.chunks else b""

    async def close(self) -> None:
        self.closed = True


def limits(**values) -> ImportLimits:
    defaults = {
        "max_archive_bytes": 1024,
        "max_extracted_bytes": 4096,
        "max_files": 10,
        "idle_seconds": 1,
        "disk_min_free_bytes": 0,
    }
    defaults.update(values)
    return ImportLimits(**defaults)


def import_options(
    tmp_path: Path,
    *,
    data=b"hello world",
    dest="imports/result.txt",
    unpack="none",
    tool_use_id="tool-1",
    body=None,
    **kwargs,
):
    answer = body or Body((data[:6], data[6:]))
    options = {
        "data_path": tmp_path,
        "url": "https://download.example.test/signed?token=secret",
        "dest": dest,
        "unpack": unpack,
        "tool_use_id": tool_use_id,
        "proxy_url": "http://proxy.internal:3128",
        "limits": limits(),
        "resolver": lambda _: ["8.8.8.8"],
        "fetcher": lambda *args: _return_body(answer, *args),
        "disk_free": lambda _: 1024**3,
    }
    options.update(kwargs)
    return options


async def collect(tmp_path: Path, **kwargs):
    events = [event async for event in run_workspace_import(**import_options(tmp_path, **kwargs))]
    assert events[-1]["type"] == "result"
    return events


async def _return_body(body, *args):
    return body


def result(events):
    return events[-1]["content"][0]["text"]


def assert_success(events, dest="imports/result.txt", files=1, size=11):
    assert events[-1]["is_error"] is False
    assert result(events) == f"{dest}\nfiles={files}\nbytes={size}"


@async_test
async def test_download_progress_and_file_land(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    events = await collect(tmp_path)
    assert events[:-1] == [
        {"type": "progress", "bytes_written": 0, "bytes_total": None},
        {"type": "progress", "bytes_written": 6, "bytes_total": None},
        {"type": "progress", "bytes_written": 11, "bytes_total": None},
    ]
    assert_success(events)
    assert (tmp_path / "workspace/imports/result.txt").read_bytes() == b"hello world"
    assert (
        not (tmp_path / "import-staging").joinpath("tool-1-" + url_import._operation_key("imports/result.txt")).exists()
    )


@async_test
@pytest.mark.parametrize("kind", ["none", "zip", "tar"])
async def test_downloaded_files_and_new_directories_belong_to_container_user(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    existing = workspace / "existing.txt"
    existing.write_text("keep")
    data = io.BytesIO()
    if kind == "zip":
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("nested/file.txt", "hello world")
        dest = "bundle"
    elif kind == "tar":
        with tarfile.open(fileobj=data, mode="w") as archive:
            info = tarfile.TarInfo("nested/file.txt")
            content = b"hello world"
            info.size = len(content)
            archive.addfile(info, io.BytesIO(content))
        dest = "bundle"
    else:
        data.write(b"hello world")
        dest = "imports/result.txt"
    fchown_calls = []
    chown_calls = []
    monkeypatch.setattr(
        url_import.os,
        "fchown",
        lambda fd, uid, gid: fchown_calls.append((fd, uid, gid)),
    )
    monkeypatch.setattr(
        url_import,
        "chown_directory",
        lambda path, uid: chown_calls.append((path, uid)),
    )

    events = await collect(
        tmp_path,
        data=data.getvalue(),
        dest=dest,
        unpack=kind,
        limits=limits(max_archive_bytes=16 * 1024),
        container_uid=1001,
    )

    assert_success(events, dest=dest)
    assert len(fchown_calls) == 1
    assert fchown_calls[0][1:] == (1001, 1001)
    assert chown_calls
    assert all(call[1] == 1001 for call in chown_calls)
    assert existing.read_text() == "keep"
    assert existing not in {call[0] for call in chown_calls}


@async_test
async def test_download_ownership_failure_rolls_back_new_file_and_parents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    existing = workspace / "existing.txt"
    existing.write_text("keep")

    def fail_chown(*_args):
        raise PermissionError("denied")

    monkeypatch.setattr(url_import.os, "fchown", fail_chown)

    events = await collect(tmp_path, container_uid=1001)

    assert result(events) == url_import.IMPORT_INCOMPLETE_TEXT
    assert not (workspace / "imports").exists()
    assert existing.read_text() == "keep"


@async_test
async def test_success_is_replayed_without_downloading(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    await collect(tmp_path)
    calls = 0

    async def fetcher(*args):
        nonlocal calls
        calls += 1
        return Body()

    events = await collect(tmp_path, fetcher=fetcher)
    assert_success(events)
    assert calls == 0
    assert len(events) == 1


@async_test
async def test_same_tool_while_in_progress_fails_immediately(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    pause = asyncio.Event()
    iterator = run_workspace_import(
        data_path=tmp_path,
        url="https://download.example.test/file",
        dest="x.txt",
        unpack="none",
        tool_use_id="tool-1",
        proxy_url="http://proxy.internal:3128",
        limits=limits(),
        resolver=lambda _: ["8.8.8.8"],
        fetcher=lambda *args: _return_body(Body(pause=pause), *args),
        disk_free=lambda _: 1024**3,
    )
    assert await anext(iterator) == {"type": "progress", "bytes_written": 0, "bytes_total": None}
    events = await collect(tmp_path, dest="x.txt", tool_use_id="tool-1")
    assert result(events) == url_import.IMPORT_IN_PROGRESS_TEXT
    pause.set()
    await iterator.aclose()
    await asyncio.sleep(0)


@async_test
async def test_success_does_not_leave_destination_migration_lock(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    await collect(tmp_path, dest="new-name.txt")
    events = await collect(tmp_path, dest="new-name.txt", tool_use_id="tool-2")
    assert result(events) == url_import.DEST_OCCUPIED_TEXT
    assert not list((tmp_path / "import-results/locks").iterdir())


@async_test
async def test_cancel_cleans_staging_and_releases_lock(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    pause = asyncio.Event()
    iterator = run_workspace_import(
        data_path=tmp_path,
        url="https://download.example.test/file",
        dest="x.txt",
        unpack="none",
        tool_use_id="tool-cancel",
        proxy_url="http://proxy.internal:3128",
        limits=limits(),
        resolver=lambda _: ["8.8.8.8"],
        fetcher=lambda *args: _return_body(Body(pause=pause), *args),
        disk_free=lambda _: 1024**3,
    )
    assert (await anext(iterator))["type"] == "progress"
    task = asyncio.ensure_future(anext(iterator))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not url_import._staging_dir(tmp_path, "tool-cancel", "x.txt").exists()
    assert not list((tmp_path / "import-results/locks").iterdir())


@async_test
async def test_redirect_and_archive_failure_have_fixed_result(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    redirect = Body()
    redirect.status = 302
    events = await collect(tmp_path, body=redirect)
    assert result(events) == url_import.URL_REJECTED_TEXT
    assert redirect.closed


@async_test
async def test_bad_archive_falls_back_to_one_file(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    events = await collect(tmp_path, data=b"not a zip", dest="single/file.bin", unpack="zip")
    assert_success(events, dest="single/file.bin", size=9)
    assert (tmp_path / "workspace/single/file.bin").read_bytes() == b"not a zip"


def test_copy_new_file_enforces_budget_before_writing(tmp_path: Path) -> None:
    target = tmp_path / "payload"
    created: list[Path] = []
    with pytest.raises(url_import._ImportFailedError) as exc_info:
        url_import._copy_new_file(target, io.BytesIO(b"x" * 100), created, tmp_path, budget=50)
    assert exc_info.value.text == url_import.IMPORT_TOO_LARGE_TEXT
    assert target.read_bytes() == b""


@async_test
async def test_archive_members_use_remaining_extracted_budget(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "workspace").mkdir()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("first.txt", "hi")
        archive.writestr("second.txt", "hi")
    budgets: list[int | None] = []
    copy_new_file = url_import._copy_new_file

    def tracked_copy(*args, budget=None, **kwargs):
        budgets.append(budget)
        return copy_new_file(*args, budget=budget, **kwargs)

    monkeypatch.setattr(url_import, "_copy_new_file", tracked_copy)
    events = await collect(tmp_path, data=data.getvalue(), dest="folder", unpack="zip")
    assert_success(events, dest="folder", files=2, size=4)
    assert budgets == [4096, 4094]


@async_test
async def test_zip_slip_removes_only_new_directory(tmp_path: Path) -> None:
    (tmp_path / "workspace/keep").mkdir(parents=True)
    (tmp_path / "workspace/keep/existing.txt").write_text("keep")
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("ok.txt", "new")
        archive.writestr("../escape.txt", "bad")
    events = await collect(tmp_path, data=data.getvalue(), dest="newdir", unpack="zip")
    assert result(events) == url_import.IMPORT_INVALID_TEXT
    assert not (tmp_path / "workspace/newdir").exists()
    assert (tmp_path / "workspace/keep/existing.txt").read_text() == "keep"


@async_test
@pytest.mark.parametrize("kind", ["zip", "tar"])
async def test_archive_symlink_is_rejected(tmp_path: Path, kind: str) -> None:
    (tmp_path / "workspace").mkdir()
    data = io.BytesIO()
    if kind == "zip":
        with zipfile.ZipFile(data, "w") as archive:
            info = zipfile.ZipInfo("link")
            info.create_system = 3
            info.external_attr = 0o120777 << 16
            archive.writestr(info, "../../outside")
    else:
        with tarfile.open(fileobj=data, mode="w") as archive:
            info = tarfile.TarInfo("link")
            info.type = tarfile.SYMTYPE
            info.linkname = "../../outside"
            archive.addfile(info)
            regular = tarfile.TarInfo("file.txt")
            regular.size = 2
            archive.addfile(regular, io.BytesIO(b"ok"))
    options = {"limits": limits(max_archive_bytes=16 * 1024)} if kind == "tar" else {}
    events = await collect(tmp_path, data=data.getvalue(), dest="newdir", unpack=kind, **options)
    assert result(events) == url_import.IMPORT_INVALID_TEXT
    assert not (tmp_path / "workspace/newdir").exists()


@pytest.mark.parametrize("unpack", ["zip", "none"])
@async_test
async def test_parent_symlink_swap_is_rejected_without_outside_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unpack: str
) -> None:
    (tmp_path / "workspace").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("parent/file.txt", "must not escape")
    payload = data.getvalue() if unpack == "zip" else b"must not escape"
    dest = "folder" if unpack == "zip" else "parent/file.txt"
    created_root = "folder" if unpack == "zip" else "parent"
    ensure_dir = url_import._ensure_dir

    def swap_parent(path, created, floor, *, container_uid=None):
        ensure_dir(path, created, floor, container_uid=container_uid)
        if path.name == "parent":
            path.rename(outside / "original-parent")
            path.symlink_to(outside, target_is_directory=True)

    monkeypatch.setattr(url_import, "_ensure_dir", swap_parent)
    events = await collect(tmp_path, data=payload, dest=dest, unpack=unpack)
    assert result(events) == url_import.IMPORT_INVALID_TEXT
    assert not (outside / "file.txt").exists()
    assert not (tmp_path / "workspace" / created_root).exists()


@async_test
async def test_workspace_floor_does_not_delete_sibling_data_path(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside/keep").write_text("keep")
    events = await collect(tmp_path, data=b"bad archive", dest="failed/../escape", unpack="zip")
    assert result(events) == url_import.IMPORT_INVALID_TEXT
    assert (tmp_path / "outside/keep").read_text() == "keep"


@async_test
async def test_download_and_zip_extraction_are_streamed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "workspace").mkdir()
    monkeypatch.setattr(Path, "read_bytes", lambda self: pytest.fail("whole-file read"))
    await collect(tmp_path)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("file.txt", "hello world")
    monkeypatch.setattr(zipfile.ZipFile, "read", lambda *args: pytest.fail("whole-entry read"))
    await collect(tmp_path, data=data.getvalue(), dest="folder", unpack="zip")
    with (tmp_path / "workspace/folder/file.txt").open() as handle:
        assert handle.read() == "hello world"


@async_test
async def test_same_tool_different_dest_is_not_dest_locked(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    pause = asyncio.Event()
    loop = asyncio.get_running_loop()
    releases: list[asyncio.Future[None]] = []

    def fetch(body):
        async def fetcher(*args):
            release = loop.create_future()
            releases.append(release)
            body.pause = None
            await release
            body.pause = pause
            pause.clear()
            return body

        return fetcher

    first = run_workspace_import(
        data_path=tmp_path,
        url="https://download.example.test/file",
        dest="x.txt",
        unpack="none",
        tool_use_id="tool-1",
        proxy_url="http://proxy.internal:3128",
        limits=limits(),
        resolver=lambda _: ["8.8.8.8"],
        fetcher=fetch(Body(pause=pause)),
        disk_free=lambda _: 1024**3,
    )
    second = run_workspace_import(
        data_path=tmp_path,
        url="https://download.example.test/file",
        dest="y.txt",
        unpack="none",
        tool_use_id="tool-1",
        proxy_url="http://proxy.internal:3128",
        limits=limits(),
        resolver=lambda _: ["8.8.8.8"],
        fetcher=fetch(Body(pause=pause)),
        disk_free=lambda _: 1024**3,
    )
    assert (await anext(first))["type"] == "progress"
    pending = asyncio.ensure_future(anext(first))
    await asyncio.sleep(0)
    assert (await anext(second))["type"] == "progress"
    await second.aclose()
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending


@async_test
async def test_tar_member_is_streamed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "workspace").mkdir()
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        info = tarfile.TarInfo("file.txt")
        info.size = 5
        archive.addfile(info, io.BytesIO(b"hello"))
    read = tarfile.ExFileObject.read

    def streamed(self, size=-1):
        assert size > 0, "whole-entry read"
        return read(self, size)

    monkeypatch.setattr(tarfile.ExFileObject, "read", streamed)
    events = await collect(
        tmp_path, data=data.getvalue(), dest="folder", unpack="tar", limits=limits(max_archive_bytes=16 * 1024)
    )
    assert_success(events, dest="folder", files=1, size=5)


@async_test
async def test_cancel_rolls_back_committed_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "workspace").mkdir()
    original = url_import._write_record

    def cancel(*args):
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        return original(*args)

    monkeypatch.setattr(url_import, "_write_record", cancel)
    with pytest.raises(asyncio.CancelledError):
        await collect(tmp_path)
    assert not (tmp_path / "workspace/imports/result.txt").exists()
    assert not (tmp_path / "workspace/imports").exists()


@async_test
async def test_closing_after_successful_result_keeps_commit_and_replay_record(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    stream = run_workspace_import(**import_options(tmp_path))
    async for frame in stream:
        if frame["type"] != "result":
            continue
        assert frame["is_error"] is False
        await stream.aclose()
        break

    assert (tmp_path / "workspace/imports/result.txt").read_bytes() == b"hello world"
    assert url_import._record_path(tmp_path, "tool-1", "imports/result.txt").is_file()


@async_test
async def test_failed_call_does_not_delete_another_calls_replay_record(tmp_path: Path) -> None:
    imported = tmp_path / "workspace/imports/result.txt"
    imported.parent.mkdir(parents=True)
    imported.write_bytes(b"hello world")
    stream = run_workspace_import(**import_options(tmp_path))

    frame = await anext(stream)
    assert frame["type"] == "result"
    assert result([frame]) == url_import.DEST_OCCUPIED_TEXT
    # Simulate the winning invocation writing its record while the failed call
    # is suspended at its error result, before that call enters finally.
    url_import._write_record(tmp_path, "tool-1", "imports/result.txt", 1, 11)
    record = url_import._record_path(tmp_path, "tool-1", "imports/result.txt")
    assert record.is_file()

    await stream.aclose()
    assert record.is_file()


@async_test
async def test_download_close_failure_preserves_cancellation(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()

    class CloseFailingBody(Body):
        def __init__(self):
            super().__init__(pause=asyncio.Event())
            self.read_started = asyncio.Event()

        async def read(self, size: int) -> bytes:
            self.read_started.set()
            return await super().read(size)

        async def close(self) -> None:
            self.closed = True
            raise OSError("close failed")

    body = CloseFailingBody()
    stream = run_workspace_import(**import_options(tmp_path, body=body))
    assert (await anext(stream))["type"] == "progress"
    pending = asyncio.ensure_future(anext(stream))
    await body.read_started.wait()
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert body.closed


@async_test
async def test_download_close_failure_does_not_break_generator_close(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()

    class CloseFailingBody(Body):
        async def close(self) -> None:
            self.closed = True
            raise OSError("close failed")

    body = CloseFailingBody((b"hello",))
    stream = run_workspace_import(**import_options(tmp_path, body=body))
    assert (await anext(stream))["bytes_written"] == 0
    assert (await anext(stream))["bytes_written"] == 5
    await stream.aclose()
    assert body.closed
    assert not (tmp_path / "import-staging" / ("tool-1-" + url_import._operation_key("imports/result.txt"))).exists()


@async_test
async def test_private_dns_reaches_egress_fetcher_and_file_lands(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    fetched = []

    async def fetcher(url, proxy, idle, addresses):
        fetched.append(addresses)
        return Body()

    for index, address in enumerate(("172.28.60.239", "127.0.0.1", "169.254.169.254")):
        dest = f"imports/{index}.txt"
        events = await collect(
            tmp_path,
            dest=dest,
            tool_use_id=f"tool-{index}",
            resolver=lambda _, address=address: [address],
            fetcher=fetcher,
        )
        assert_success(events, dest=dest)

    assert fetched == [["172.28.60.239"], ["127.0.0.1"], ["169.254.169.254"]]


@async_test
async def test_invalid_resolved_address_is_rejected_before_fetch(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    called = False

    async def fetcher(*args):
        nonlocal called
        called = True
        return Body()

    events = await collect(tmp_path, resolver=lambda _: ["not-an-ip"], fetcher=fetcher)
    assert result(events) == url_import.URL_REJECTED_TEXT
    assert not called


@async_test
async def test_dns_resolution_is_offloaded_and_validated_address_reaches_fetcher(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    main_thread = threading.get_ident()
    resolver_threads = []
    fetched = []

    def resolver(host):
        resolver_threads.append(threading.get_ident())
        return ["8.8.8.8"]

    async def fetcher(url, proxy, idle, addresses):
        fetched.append((url, proxy, idle, addresses, threading.get_ident()))
        return Body()

    await collect(tmp_path, resolver=resolver, fetcher=fetcher)
    assert resolver_threads
    assert resolver_threads[0] != main_thread
    assert fetched[0][:4] == (
        "https://download.example.test/signed?token=secret",
        "http://proxy.internal:3128",
        1,
        ["8.8.8.8"],
    )
    assert fetched[0][4] == main_thread


@async_test
async def test_commit_is_offloaded_and_sends_keepalive_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "workspace").mkdir()
    main_thread = threading.get_ident()
    worker_threads = []
    entered = threading.Event()
    release = threading.Event()
    original = url_import._commit

    def slow_commit(*args, **kwargs):
        worker_threads.append(threading.get_ident())
        entered.set()
        assert release.wait(2), "test timed out waiting to release commit"
        return original(*args, **kwargs)

    monkeypatch.setattr(url_import, "_commit", slow_commit)
    monkeypatch.setattr(url_import, "_COMMIT_KEEPALIVE_SECONDS", 0.01)
    pending = asyncio.create_task(collect(tmp_path))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        # The worker is still blocked, but the event loop must remain able to
        # run this timer and emit several unchanged-position keepalive frames.
        await asyncio.sleep(0.035)
        assert not pending.done()
        release.set()
        events = await asyncio.wait_for(pending, 1)
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    assert worker_threads
    assert worker_threads[0] != main_thread
    final_position_frames = [
        event
        for event in events
        if event["type"] == "progress" and event["bytes_written"] == 11 and event["bytes_total"] is None
    ]
    assert len(final_position_frames) >= 3  # download completion + at least two keepalives
    assert_success(events)


@async_test
async def test_saturated_commit_pool_does_not_block_third_import_keepalive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "workspace").mkdir()
    original = url_import._commit
    entered_lock = threading.Lock()
    entered = 0
    both_entered = threading.Event()
    release = threading.Event()

    def blocking_commit(*args, **kwargs):
        nonlocal entered
        with entered_lock:
            entered += 1
            if entered == 2:
                both_entered.set()
        assert release.wait(2), "test timed out waiting to release commits"
        return original(*args, **kwargs)

    monkeypatch.setattr(url_import, "_commit", blocking_commit)
    monkeypatch.setattr(url_import, "_COMMIT_KEEPALIVE_SECONDS", 0.01)
    executor = ThreadPoolExecutor(max_workers=2)
    first = second = None
    third = None
    try:
        first = asyncio.create_task(
            collect(tmp_path, dest="imports/first.txt", tool_use_id="tool-1", commit_executor=executor)
        )
        second = asyncio.create_task(
            collect(tmp_path, dest="imports/second.txt", tool_use_id="tool-2", commit_executor=executor)
        )
        assert await asyncio.to_thread(both_entered.wait, 1)

        third = run_workspace_import(
            **import_options(tmp_path, dest="imports/third.txt", tool_use_id="tool-3", commit_executor=executor)
        )
        third_events = [await asyncio.wait_for(anext(third), 0.2)]
        assert third_events[0]["bytes_written"] == 0
        # One final-position frame comes from download completion. The next one
        # must come from the commit wait loop while both workers remain occupied.
        while sum(frame["type"] == "progress" and frame["bytes_written"] == 11 for frame in third_events) < 2:
            third_events.append(await asyncio.wait_for(anext(third), 0.2))
        assert not release.is_set()

        release.set()
        third_events.extend([frame async for frame in third])
        assert_success(third_events, dest="imports/third.txt")
        assert_success(await first, dest="imports/first.txt")
        assert_success(await second, dest="imports/second.txt")
    finally:
        release.set()
        if third is not None:
            await third.aclose()
        await asyncio.gather(*(task for task in (first, second) if task is not None), return_exceptions=True)
        await asyncio.to_thread(executor.shutdown, wait=True)


@async_test
async def test_cancel_waits_for_commit_worker_before_removing_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "workspace").mkdir()
    entered = threading.Event()
    cancel_seen = threading.Event()
    release = threading.Event()
    staging_during_cancel = []

    def blocking_commit(*args, **kwargs):
        payload = args[3]
        entered.set()
        assert kwargs["cancel_event"].wait(2), "commit cancellation was not signalled"
        cancel_seen.set()
        staging_during_cancel.append(payload.parent.exists())
        assert release.wait(2), "test timed out waiting to release commit"
        return 1, 11

    monkeypatch.setattr(url_import, "_commit", blocking_commit)
    pending = asyncio.create_task(collect(tmp_path))
    try:
        assert await asyncio.to_thread(entered.wait, 1)
        pending.cancel()
        assert await asyncio.to_thread(cancel_seen.wait, 1)
        await asyncio.sleep(0.02)
        assert not pending.done(), "cancellation must wait for the file worker to exit"
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await pending
    finally:
        release.set()
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    assert staging_during_cancel == [True]
    assert not (tmp_path / "import-staging" / ("tool-1-" + url_import._operation_key("imports/result.txt"))).exists()


@async_test
async def test_proxy_download_pins_ip_and_preserves_host_and_tls_name(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    class Response:
        status_code = 200
        headers = {}

        async def aiter_raw(self):
            yield b"payload"

        async def aclose(self):
            captured["response_closed"] = True

    class Client:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def build_request(self, method, url, **kwargs):
            captured["request"] = (method, url, kwargs)
            return object()

        async def send(self, request, stream):
            captured["stream"] = stream
            return Response()

        async def aclose(self):
            captured["client_closed"] = True

    monkeypatch.setattr(url_import.httpx, "AsyncClient", Client)
    body = await url_import._proxy_download(
        "https://download.example.test/signed?token=secret",
        "http://proxy.internal:3128",
        60,
        ["8.8.8.8"],
    )
    method, url, options = captured["request"]
    assert method == "GET"
    assert str(url) == "https://8.8.8.8/signed?token=secret"
    assert options["headers"]["Host"] == "download.example.test"
    assert options["extensions"]["sni_hostname"] == "download.example.test"
    backend = captured["transport"]._pool._network_backend
    assert (backend._address, backend._hostname) == ("8.8.8.8", "download.example.test")
    assert await body.read(4) == b"payl"
    assert await body.read(16) == b"oad"
    await body.close()
    assert captured["response_closed"] is True
    assert captured["client_closed"] is True


@async_test
async def test_tunnel_tls_uses_original_hostname_only_for_pinned_ip() -> None:
    calls = []

    class Stream:
        async def start_tls(self, context, server_hostname=None, timeout=None):
            calls.append(server_hostname)
            return self

    stream = url_import._OriginalSniStream(Stream(), "8.8.8.8", "download.example.test")
    await stream.start_tls(object(), server_hostname="8.8.8.8")
    await stream.start_tls(object(), server_hostname="proxy.internal")
    assert calls == ["download.example.test", "proxy.internal"]


@async_test
async def test_connect_tunnel_uses_pinned_ip_and_original_sni_end_to_end() -> None:
    class Stream(url_import.httpcore.AsyncNetworkStream):
        def __init__(self):
            self.responses = [b"HTTP/1.1 200 Connection established\r\n\r\n"]
            self.writes = []
            self.tls_names = []

        async def read(self, max_bytes, timeout=None):
            return self.responses.pop(0) if self.responses else b""

        async def write(self, buffer, timeout=None):
            self.writes.append(buffer)

        async def aclose(self):
            pass

        async def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            self.tls_names.append(server_hostname)
            self.responses.append(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nhello")
            return self

    class Backend(url_import.httpcore.AsyncNetworkBackend):
        def __init__(self):
            self.stream = Stream()
            self.connections = []

        async def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
            self.connections.append((host, port))
            return self.stream

        async def connect_unix_socket(self, path, timeout=None, socket_options=None):
            raise AssertionError("unexpected unix socket")

        async def sleep(self, seconds):
            pass

    transport = url_import._PinnedProxyTransport("http://proxy.internal:3128", "8.8.8.8", "download.example.test")
    backend = Backend()
    transport._pool._network_backend._backend = backend
    async with url_import.httpx.AsyncClient(transport=transport) as client:
        response = await client.send(
            client.build_request(
                "GET",
                "https://8.8.8.8/signed?token=secret",
                headers={"Host": "download.example.test"},
            ),
            stream=True,
        )
        assert await response.aread() == b"hello"

    wire = b"".join(backend.stream.writes)
    assert b"CONNECT 8.8.8.8:443 HTTP/1.1" in wire
    assert b"GET /signed?token=secret HTTP/1.1" in wire
    assert b"Host: download.example.test" in wire
    assert backend.connections == [("proxy.internal", 3128)]
    assert backend.stream.tls_names == ["download.example.test"]


@async_test
async def test_disk_floor_is_checked_before_download(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    called = False

    async def fetcher(*args):
        nonlocal called
        called = True
        return Body()

    events = await collect(tmp_path, fetcher=fetcher, disk_free=lambda _: 100)
    assert result(events) == url_import.IMPORT_TOO_LARGE_TEXT
    assert not called
    assert not (tmp_path / "import-staging").exists()


@async_test
async def test_same_tool_different_destinations_keep_independent_staging_and_records(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    first_pause = asyncio.Event()
    first_body = Body(pause=first_pause)
    first = asyncio.ensure_future(collect(tmp_path, dest="imports/first.txt", body=first_body))
    while not url_import._staging_dir(tmp_path, "tool-1", "imports/first.txt").exists():
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    second = await collect(tmp_path, dest="imports/second.txt")

    assert url_import._staging_dir(tmp_path, "tool-1", "imports/first.txt").exists()
    assert not (tmp_path / "workspace/imports/first.txt").exists()
    assert_success(second, dest="imports/second.txt")
    first_pause.set()
    first_events = await first
    assert_success(first_events, dest="imports/first.txt")
    assert (tmp_path / "workspace/imports/first.txt").read_bytes() == b"hello world"
    for dest in ("imports/first.txt", "imports/second.txt"):
        assert json.loads(url_import._record_path(tmp_path, "tool-1", dest).read_text()) == {
            "dest": dest,
            "files": 1,
            "bytes": 11,
        }
    assert not list((tmp_path / "import-staging").iterdir())


@async_test
async def test_cancel_one_destination_preserves_other_download_and_record(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    cancelled_body = Body(pause=asyncio.Event())
    survivor_pause = asyncio.Event()
    survivor_body = Body(pause=survivor_pause)
    cancelled = asyncio.ensure_future(collect(tmp_path, dest="imports/cancelled.txt", body=cancelled_body))
    survivor = asyncio.ensure_future(collect(tmp_path, dest="imports/survivor.txt", body=survivor_body))
    while not (
        url_import._staging_dir(tmp_path, "tool-1", "imports/cancelled.txt").exists()
        and url_import._staging_dir(tmp_path, "tool-1", "imports/survivor.txt").exists()
    ):
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    cancelled.cancel()
    with pytest.raises(asyncio.CancelledError):
        await cancelled

    assert url_import._staging_dir(tmp_path, "tool-1", "imports/survivor.txt").exists()
    survivor_pause.set()
    assert_success(await survivor, dest="imports/survivor.txt")
    assert (tmp_path / "workspace/imports/survivor.txt").read_bytes() == b"hello world"
    record = json.loads(url_import._record_path(tmp_path, "tool-1", "imports/survivor.txt").read_text())
    assert record["dest"] == "imports/survivor.txt"
    assert not list((tmp_path / "import-staging").iterdir())


@async_test
async def test_failed_download_does_not_delete_other_destination_record(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    successful_dest = "imports/survivor.txt"
    await collect(tmp_path, dest=successful_dest)

    async def fetcher(url, *args):
        if url.endswith("/failed.txt"):
            body = Body()
            body.status = 503
            return body
        return Body()

    failed_dest = "imports/failed.txt"
    events = await collect(tmp_path, dest=failed_dest, url="https://download.example.test/failed.txt", fetcher=fetcher)

    assert result(events) == url_import.IMPORT_INCOMPLETE_TEXT
    assert not url_import._record_path(tmp_path, "tool-1", failed_dest).exists()
    assert (tmp_path / "workspace" / successful_dest).exists()
    assert url_import._record_path(tmp_path, "tool-1", successful_dest).is_file()
    replayed = await collect(tmp_path, dest=successful_dest, fetcher=fetcher)
    assert_success(replayed, dest=successful_dest)
    assert len(replayed) == 1


@async_test
async def test_interleaved_and_repeated_destination_replays_do_not_download(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    calls = 0

    async def fetcher(*args):
        nonlocal calls
        calls += 1
        return Body()

    url_a = "https://download.example.test/a.txt"
    url_b = "https://download.example.test/b.txt"
    first_a = await collect(tmp_path, dest="imports/a.txt", fetcher=fetcher, url=url_a)
    await collect(tmp_path, dest="imports/b.txt", fetcher=fetcher, url=url_b)
    second_a = await collect(tmp_path, dest="imports/a.txt", fetcher=fetcher, url=url_a)
    repeated_a = await collect(tmp_path, dest="imports/a.txt", fetcher=fetcher, url=url_a)

    assert_success(second_a, dest="imports/a.txt")
    assert result(repeated_a) == result(first_a)
    assert len(second_a) == len(repeated_a) == 1
    assert calls == 2
    assert (tmp_path / "workspace/imports/a.txt").exists()
    assert (tmp_path / "workspace/imports/b.txt").exists()


@async_test
async def test_truncated_record_is_rebuilt_after_successful_download(tmp_path: Path) -> None:
    (tmp_path / "workspace").mkdir()
    record_path = url_import._record_path(tmp_path, "tool-1", "imports/result.txt")
    record_path.parent.mkdir(parents=True)
    record_path.write_text('{"dest":')
    calls = 0

    async def fetcher(*args):
        nonlocal calls
        calls += 1
        return Body()

    events = await collect(tmp_path, fetcher=fetcher)
    assert_success(events)
    assert calls == 1
    assert json.loads(record_path.read_text()) == {"dest": "imports/result.txt", "files": 1, "bytes": 11}
    replayed = await collect(tmp_path, fetcher=fetcher)
    assert_success(replayed)
    assert len(replayed) == 1
    assert calls == 1


@async_test
async def test_record_write_failure_rolls_back_new_file_and_preserves_existing_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "workspace").mkdir()
    await collect(tmp_path, dest="imports/old.txt")
    old_path = url_import._record_path(tmp_path, "tool-1", "imports/old.txt")
    old_record = json.loads(old_path.read_text())

    def fail_write(*args):
        raise OSError("disk full")

    monkeypatch.setattr(url_import, "_write_record", fail_write)
    other_dest = "imports/failed.txt"
    events = await collect(tmp_path, dest=other_dest)
    assert result(events) == url_import.IMPORT_INCOMPLETE_TEXT
    assert not (tmp_path / "workspace/imports/failed.txt").exists()
    assert not url_import._record_path(tmp_path, "tool-1", other_dest).exists()
    assert (tmp_path / "workspace/imports/old.txt").exists()
    assert json.loads(old_path.read_text()) == old_record


@async_test
async def test_atomic_record_replace_failure_rolls_back_file_and_cleans_temporary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "workspace").mkdir()
    dest = "imports/old.txt"
    await collect(tmp_path, dest=dest)
    old_path = url_import._record_path(tmp_path, "tool-1", dest)
    old_record = json.loads(old_path.read_text())
    real_replace = Path.replace

    def fail_replace(self, target):
        if self.parent == old_path.parent and self.name.startswith("."):
            raise OSError("replace failed")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_replace)
    other_dest = "imports/new.txt"
    events = await collect(tmp_path, dest=other_dest)

    assert result(events) == url_import.IMPORT_INCOMPLETE_TEXT
    assert not (tmp_path / "workspace/imports/new.txt").exists()
    assert (tmp_path / "workspace/imports/old.txt").exists()
    assert json.loads(old_path.read_text()) == old_record
    assert list(old_path.parent.glob(f".{old_path.name}.*")) == []
    assert not url_import._record_path(tmp_path, "tool-1", other_dest).exists()
