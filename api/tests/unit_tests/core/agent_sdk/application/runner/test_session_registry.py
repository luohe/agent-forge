"""SessionRegistry 的 closed-aware 重建与身份守卫(决策 6 修订,A2)。

锚定 T1 根因:ephemeral actor terminal 自回收(杀 CLI)后,同一 session 的
下一次 run 撞上 closed-but-registered actor → RuntimeControlError → 曾以 500
爆出。registry 现在必须:

- ``get_or_create`` 对已关闭且 disconnect 完成的 actor 透明重建;
- 对 disconnect 仍待重试的 actor 保持原状(调用方获 409,回收 sweep 重试);
- ``close(sid, actor=old)`` 时若条目已重建为新 actor,跳过关闭与摘表。

全部用 monkeypatch 的 FakeActor,不起真实 writer/reader。
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from core.agent_sdk.application.runner import session_registry as registry_module
from core.agent_sdk.application.runner.app_event_bus import AppRuntimeEvent
from core.agent_sdk.application.runner.session_registry import SessionRegistry
from core.agent_sdk.application.runner.trigger_instruction_store import TriggerInstructionStore


class FakeActor:
    """SessionRegistry 实际需要的最小 act 面:is_closed / is_disconnected / start / close。"""

    def __init__(self, **kwargs) -> None:
        self.session_id = kwargs["session_id"]
        self.close_callback = kwargs.get("close_callback")
        self._closed = False
        self._disconnected = False
        self.close_calls = 0
        self.close_force_flags: list[bool] = []
        self.start_calls = 0
        self.options = kwargs.get("options")
        self.preserve_runtime_controls = False
        self.runtime_controls = (None, None)

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def is_disconnected(self) -> bool:
        return self._disconnected

    async def start(self) -> None:
        self.start_calls += 1

    async def close(self, *, force: bool = False) -> None:
        self.close_calls += 1
        self.close_force_flags.append(force)
        self._closed = True


@pytest.fixture
def registry_and_spawn(monkeypatch):
    """把 registry 模块里的 SessionActor 换成 FakeActor,并记录每个实例。"""
    spawned: list[FakeActor] = []

    def _spawn(**kwargs) -> FakeActor:
        actor = FakeActor(**kwargs)
        spawned.append(actor)
        return actor

    monkeypatch.setattr(registry_module, "SessionActor", _spawn)
    registry = SessionRegistry(runtime_factory=lambda _sid: object())
    return registry, spawned


class TestGetOrCreateClosedAware:
    def test_live_actor_is_reused(self, registry_and_spawn):
        async def run() -> None:
            registry, spawned = registry_and_spawn
            first = await registry.get_or_create("s1")
            again = await registry.get_or_create("s1")
            assert again is first
            assert len(spawned) == 1

        asyncio.run(run())

    def test_closed_disconnected_actor_is_transparently_rebuilt(self, registry_and_spawn):
        """closed + CLI 已释放 → 同 id 换一个新 actor,resume 由新进程承接。"""

        async def run() -> None:
            registry, spawned = registry_and_spawn
            old = await registry.get_or_create("s1")
            old._closed = True
            old._disconnected = True

            new = await registry.get_or_create("s1")

            assert new is not old
            assert spawned == [old, new]
            assert registry.get("s1") is new
            assert new.start_calls == 1

        asyncio.run(run())

    def test_forced_rebuild_restores_runtime_controls_once(self, registry_and_spawn):
        async def run() -> None:
            registry, spawned = registry_and_spawn
            private_handle = object()
            registry._options_factory = lambda _sid: SimpleNamespace(
                permission_mode="bypassPermissions",
                model="launch-model",
                _private_handle=private_handle,
            )
            old = await registry.get_or_create("s1")
            old.preserve_runtime_controls = True
            old.runtime_controls = ("default", "runtime-model")
            await registry.close("s1")
            old._disconnected = True

            new = await registry.get_or_create("s1")
            assert new is not old
            assert new.options.permission_mode == "default"
            assert new.options.model == "runtime-model"
            assert new.options._private_handle is private_handle
            assert new.options is not old.options
            assert registry._runtime_controls == {}
            assert len(spawned) == 2

        asyncio.run(run())

    def test_closed_but_disconnect_pending_actor_is_kept(self, registry_and_spawn):
        """CLI 还挂着(disconnect 失败待 sweep 重试)→ 原地保留;调用方拿 409(RuntimeControlError),
        回收 sweep 完成后下一次才会走重建。"""

        async def run() -> None:
            registry, spawned = registry_and_spawn
            old = await registry.get_or_create("s1")
            old._closed = True
            old._disconnected = False

            returned = await registry.get_or_create("s1")

            assert returned is old
            assert len(spawned) == 1

        asyncio.run(run())


class TestIdentityGuardedClose:
    def test_close_with_expected_actor_skips_rebuilt_entry(self, registry_and_spawn):
        """ephemeral 回收回调晚到:表里已是新 actor 时不得动它(关或摘表)。"""

        async def run() -> None:
            registry, spawned = registry_and_spawn
            old = await registry.get_or_create("s1")
            old._closed = True
            old._disconnected = True
            new = await registry.get_or_create("s1")

            await registry.close("s1", actor=old)

            assert new.close_calls == 0
            assert registry.get("s1") is new

        asyncio.run(run())

    def test_close_with_expected_actor_closes_and_pops_it(self, registry_and_spawn):
        async def run() -> None:
            registry, _spawned = registry_and_spawn
            old = await registry.get_or_create("s1")
            old._disconnected = True  # close() 完成后视为 CLI 已释放

            await registry.close("s1", actor=old)

            assert old.close_calls == 1
            assert registry.get("s1") is None

        asyncio.run(run())

    def test_close_without_expected_never_pops_rebuilt_entry(self, registry_and_spawn):
        """竞态:close() 进行期间条目被 get_or_create 重建。

        身份守卫必须保证只关旧的、不摘新的 —— 否则重建的新 actor 会被一次
        迟到的扫表偷偷摘掉,下一个 run 才 "凭空" 又重建一次。
        """

        async def run() -> None:
            registry, _spawned = registry_and_spawn
            old = await registry.get_or_create("s1")

            rebuild_during_close: list[object] = []

            async def _close_and_race() -> None:
                old._closed = True
                old._disconnected = True
                # close() 已读完表之后、pop 之前,另一个请求重建了条目
                rebuild_during_close.append(await registry.get_or_create("s1"))

            old.close = _close_and_race  # type: ignore[assignment]

            await registry.close("s1")

            rebuilt = rebuild_during_close[0]
            assert rebuilt is not old
            assert isinstance(rebuilt, FakeActor)
            assert rebuilt.close_calls == 0
            assert registry.get("s1") is rebuilt

        asyncio.run(run())


class DeleteActor:
    """删除路径真正触及的最小 act 面:``close_if_idle`` 的忙/闲裁决。

    不模拟真实关闭动作 —— registry 的 delete 在 ``close_if_idle`` 返回 True
    后自行把条目摘表并 unlink,这里只需记调用与返回裁决。
    """

    def __init__(self, *, idle: bool = True) -> None:
        self.idle = idle
        self.close_if_idle_calls = 0

    async def close_if_idle(self) -> bool:
        self.close_if_idle_calls += 1
        return self.idle


@pytest.fixture
def unlink_recorder(monkeypatch):
    """把 registry 模块的 ``unlink_transcripts`` 换成记录器,可注入失败。"""
    calls: list[str] = []

    def _record(session_id: str) -> None:
        calls.append(session_id)

    monkeypatch.setattr(registry_module, "unlink_transcripts", _record)
    return calls


def _plain_registry() -> SessionRegistry:
    return SessionRegistry(runtime_factory=lambda _sid: object())


class TestDeleteTranscript:
    def test_delete_without_actor_unlinks_and_returns_deleted(self, unlink_recorder):
        async def run() -> None:
            registry = _plain_registry()
            assert await registry.delete("s1") == "deleted"
            assert unlink_recorder == ["s1"]

        asyncio.run(run())

    def test_delete_discards_the_stored_trigger_instruction(self, unlink_recorder, tmp_path):
        async def run() -> None:
            store = TriggerInstructionStore(str(tmp_path))
            store.write("s1", "只做巡检。")
            registry = SessionRegistry(
                runtime_factory=lambda _sid: object(),
                trigger_instruction_store=store,
            )
            assert await registry.delete("s1") == "deleted"
            assert store.read("s1") is None

        asyncio.run(run())

    def test_delete_busy_actor_keeps_the_stored_trigger_instruction(self, unlink_recorder, tmp_path):
        async def run() -> None:
            store = TriggerInstructionStore(str(tmp_path))
            store.write("s1", "只做巡检。")
            registry = SessionRegistry(
                runtime_factory=lambda _sid: object(),
                trigger_instruction_store=store,
            )
            registry._actors["s1"] = DeleteActor(idle=False)
            assert await registry.delete("s1") == "busy"
            assert store.read("s1") == "只做巡检。"

        asyncio.run(run())

    def test_delete_busy_actor_returns_busy_and_leaves_actor(self, unlink_recorder):
        """在途 run 的 actor → busy,不摘表、不 unlink,下一次重试再删。"""

        async def run() -> None:
            registry = _plain_registry()
            actor = DeleteActor(idle=False)
            registry._actors["s1"] = actor

            assert await registry.delete("s1") == "busy"
            assert actor.close_if_idle_calls == 1
            assert registry.get("s1") is actor
            assert unlink_recorder == []

        asyncio.run(run())

    def test_delete_idle_actor_pops_and_unlinks(self, unlink_recorder):
        async def run() -> None:
            registry = _plain_registry()
            actor = DeleteActor(idle=True)
            registry._actors["s1"] = actor

            assert await registry.delete("s1") == "deleted"
            assert actor.close_if_idle_calls == 1
            assert registry.get("s1") is None
            assert unlink_recorder == ["s1"]

        asyncio.run(run())

    def test_delete_concurrent_rebuild_returns_busy_without_unlink(self, unlink_recorder):
        """close_if_idle 返回 True 后、摘表前,条目被 get_or_create 重建 → busy。

        此刻 session 又活了,不能 unlink 它的 transcript。
        """

        async def run() -> None:
            registry = _plain_registry()
            old = DeleteActor(idle=True)
            new = DeleteActor(idle=True)
            registry._actors["s1"] = old

            async def _close_and_rebuild() -> bool:
                # 模拟 close 窗口内另一请求重建了同 id 的 actor
                registry._actors["s1"] = new
                return True

            old.close_if_idle = _close_and_rebuild  # type: ignore[method-assign]

            assert await registry.delete("s1") == "busy"
            assert registry.get("s1") is new
            assert unlink_recorder == []

        asyncio.run(run())

    def test_delete_unlink_oserror_propagates(self, monkeypatch):
        def _raise(_session_id: str) -> None:
            raise OSError("boom")

        monkeypatch.setattr(registry_module, "unlink_transcripts", _raise)

        async def run() -> None:
            registry = _plain_registry()
            with pytest.raises(OSError):
                await registry.delete("s1")

        asyncio.run(run())

    def test_delete_many_mixes_deleted_busy_and_unlink_failure(self, monkeypatch):
        calls: list[str] = []

        def _record_or_fail(session_id: str) -> None:
            if session_id == "s3":
                raise OSError("boom")
            calls.append(session_id)

        monkeypatch.setattr(registry_module, "unlink_transcripts", _record_or_fail)

        async def run() -> None:
            registry = _plain_registry()
            registry._actors["s2"] = DeleteActor(idle=False)

            result = await registry.delete_many(["s1", "s2", "s3", "s4"])

            # s3 的 unlink 失败被跳过(既不 deleted 也不 busy),留给下次重试。
            # 并发 unlink 不保证 calls 的先后,结果列表仍按输入顺序。
            assert result == {"deleted": ["s1", "s4"], "busy": ["s2"]}
            assert sorted(calls) == ["s1", "s4"]

        asyncio.run(run())

    def test_delete_many_timeout_skips_hung_session(self, monkeypatch, unlink_recorder):
        monkeypatch.setattr(registry_module, "_DELETE_MANY_SESSION_TIMEOUT_SECONDS", 0.05)

        class SlowActor(DeleteActor):
            async def close_if_idle(self) -> bool:
                await asyncio.sleep(5)
                return True

        async def run() -> None:
            registry = _plain_registry()
            registry._actors["slow"] = SlowActor()

            result = await registry.delete_many(["s1", "slow"])

            assert result == {"deleted": ["s1"], "busy": []}
            assert unlink_recorder == ["s1"]

        asyncio.run(run())

    def test_delete_many_budget_skips_without_unlinking(self, monkeypatch, unlink_recorder):
        monkeypatch.setattr(registry_module, "_DELETE_MANY_BUDGET_SECONDS", 0.0)

        async def run() -> None:
            registry = _plain_registry()

            result = await registry.delete_many(["s1"])

            assert result == {"deleted": [], "busy": []}
            assert unlink_recorder == []

        asyncio.run(run())


# --- AppEventBus 阶段 B: registry 盖章 + D7 有序对 ---------------------------


class RecordingReporter:
    def __init__(self) -> None:
        self.calls: list[tuple[AppRuntimeEvent, int | None]] = []
        self.result = True

    async def report(self, event: AppRuntimeEvent, *, attempts: int | None = None) -> bool:
        self.calls.append((event, attempts))
        return self.result


def _scoped_registry(reporter: object | None = None) -> SessionRegistry:
    return SessionRegistry(
        runtime_factory=lambda _sid: object(),
        app_id="app-1",
        runtime_role="preview",
        app_event_reporter=reporter,  # type: ignore[arg-type]
    )


def test_end_emit_runs_t2_before_t1() -> None:
    async def run() -> None:
        registry = SessionRegistry(
            runtime_factory=lambda _sid: object(),
            app_id="app-1",
            runtime_role="preview",
        )
        queue = registry.app_events.subscribe()
        qsize_at_t2: list[int] = []

        class OrderedReporter:
            async def report(self, event: AppRuntimeEvent, *, attempts: int | None = None) -> bool:
                qsize_at_t2.append(queue.qsize())
                return True

        registry._app_event_reporter = OrderedReporter()

        await registry._emit_app_event("sess-1", "tenant-1", is_end=True)

        assert qsize_at_t2 == [0]  # T2 ran while the bus was still empty
        event = queue.get_nowait()  # then T1 landed
        assert event.seq == 1
        assert event.app_id == "app-1"
        assert event.role == "preview"
        assert event.tenant_id == "tenant-1"
        assert event.session_id == "sess-1"

    asyncio.run(run())


def test_start_emit_is_t1_only() -> None:
    async def run() -> None:
        reporter = RecordingReporter()
        registry = _scoped_registry(reporter)
        queue = registry.app_events.subscribe()

        await registry._emit_app_event("sess-1", "tenant-1", is_end=False)

        assert reporter.calls == []  # start never touches T2
        event = queue.get_nowait()
        assert event.seq == 1
        assert event.role == "preview"

    asyncio.run(run())


def test_end_t2_failure_still_emits_t1_and_retries_in_background() -> None:
    async def run() -> None:
        reporter = RecordingReporter()
        reporter.result = False
        registry = _scoped_registry(reporter)
        queue = registry.app_events.subscribe()

        await registry._emit_app_event("sess-1", None, is_end=True)

        # T1 fired synchronously regardless of the T2 rejection.
        assert queue.qsize() == 1

        # The failed first attempt handed the remaining retries to a background task.
        for _ in range(20):
            await asyncio.sleep(0)
            if len(reporter.calls) >= 2:
                break
        assert len(reporter.calls) == 2
        assert reporter.calls[0][1] == 1  # first attempt only
        assert reporter.calls[1][1] is None  # background uses the default bound

    asyncio.run(run())


def test_close_all_drains_pending_retry_tasks() -> None:
    """P2 teardown drain: close_all() awaits an in-flight background T2 retry instead of leaking it."""

    async def run() -> None:
        retry_started = asyncio.Event()
        gate = asyncio.Event()
        retry_completed = asyncio.Event()

        class GatedReporter:
            async def report(self, event: AppRuntimeEvent, *, attempts: int | None = None) -> bool:
                if attempts == 1:
                    return False  # first attempt fails → a background retry is spawned
                retry_started.set()
                await gate.wait()
                retry_completed.set()
                return True

        registry = _scoped_registry(GatedReporter())

        await registry._emit_app_event("sess-1", None, is_end=True)
        await retry_started.wait()  # the retry task is now blocked on ``gate``

        close_task = asyncio.create_task(registry.close_all())
        for _ in range(20):
            await asyncio.sleep(0)
        # close_all() must wait for the in-flight retry, not return past it.
        assert not close_task.done()

        gate.set()
        await close_task

        assert retry_completed.is_set()
        assert registry._retry_report_tasks == set()

    asyncio.run(run())


def test_close_all_awaits_tracked_sdk_cleanup() -> None:
    async def run() -> None:
        registry = SessionRegistry(runtime_factory=lambda _sid: object())
        release = asyncio.Event()

        async def wait_for_cleanup() -> None:
            await release.wait()

        cleanup = asyncio.create_task(wait_for_cleanup())
        registry._track_background_task(cleanup)

        close_task = asyncio.create_task(registry.close_all())
        await asyncio.sleep(0)
        assert close_task.done() is False
        release.set()
        await asyncio.wait_for(close_task, timeout=0.1)
        assert registry._background_tasks == set()

    asyncio.run(run())


@pytest.fixture
def spawn_kwargs_recorder(monkeypatch):
    spawned: list[dict] = []

    def _spawn(**kwargs) -> FakeActor:
        spawned.append(kwargs)
        return FakeActor(**kwargs)

    monkeypatch.setattr(registry_module, "SessionActor", _spawn)
    return spawned


def test_close_all_drains_cleanup_registered_during_shutdown() -> None:
    async def run() -> None:
        registry = SessionRegistry(runtime_factory=lambda _sid: object())
        release_first = asyncio.Event()
        release_late = asyncio.Event()
        late_started = asyncio.Event()

        async def late_cleanup() -> None:
            late_started.set()
            await release_late.wait()

        async def first_cleanup() -> None:
            await release_first.wait()
            registry._track_background_task(asyncio.create_task(late_cleanup()))

        registry._track_background_task(asyncio.create_task(first_cleanup()))
        close_task = asyncio.create_task(registry.close_all())
        await asyncio.sleep(0)
        release_first.set()
        await asyncio.wait_for(late_started.wait(), timeout=0.1)
        assert close_task.done() is False
        release_late.set()
        await asyncio.wait_for(close_task, timeout=0.1)
        assert registry._background_tasks == set()
        with pytest.raises(RuntimeError, match="shutting down"):
            await registry.get_or_create("after-shutdown")

    asyncio.run(run())


def test_replacement_captures_controls_before_late_old_close_callback(spawn_kwargs_recorder) -> None:
    async def run() -> None:
        registry = SessionRegistry(
            runtime_factory=lambda _sid: object(),
            options_factory=lambda _sid: SimpleNamespace(permission_mode="bypassPermissions", model="default-model"),
        )
        registry._actors["s1"] = SimpleNamespace(
            is_closed=True,
            is_disconnected=True,
            preserve_runtime_controls=True,
            runtime_controls=("plan", "restricted-model"),
        )

        await registry.get_or_create("s1")

        options = spawn_kwargs_recorder[0]["options"]
        assert options.permission_mode == "plan"
        assert options.model == "restricted-model"

    asyncio.run(run())


def test_close_all_forces_actors_and_bounds_stuck_cleanup(monkeypatch) -> None:
    monkeypatch.setattr(registry_module, "_SHUTDOWN_CLEANUP_TIMEOUT_SECONDS", 0.01)

    async def run() -> None:
        registry = SessionRegistry(runtime_factory=lambda _sid: object())
        actor = FakeActor(session_id="s1")
        registry._actors["s1"] = actor
        cancelled = asyncio.Event()

        async def stuck_cleanup() -> None:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                cancelled.set()
                raise

        registry._track_background_task(asyncio.create_task(stuck_cleanup()))
        started = asyncio.get_running_loop().time()
        await asyncio.wait_for(registry.close_all(), timeout=0.2)

        assert asyncio.get_running_loop().time() - started < 0.2
        assert actor.close_force_flags == [True]
        await asyncio.wait_for(cancelled.wait(), timeout=0.1)

    asyncio.run(run())


def test_registry_threads_app_event_emitter_only_when_app_scoped(spawn_kwargs_recorder):
    async def run() -> None:
        spawned = spawn_kwargs_recorder

        scoped = SessionRegistry(
            runtime_factory=lambda _sid: object(),
            app_id="app-1",
            runtime_role="preview",
        )
        await scoped.get_or_create("s1")

        bare = SessionRegistry(runtime_factory=lambda _sid: object())
        await bare.get_or_create("s2")

        assert spawned[0]["app_event_emitter"] is not None
        assert spawned[1]["app_event_emitter"] is None

    asyncio.run(run())
