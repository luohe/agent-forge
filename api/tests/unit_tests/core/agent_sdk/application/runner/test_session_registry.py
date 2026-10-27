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

import pytest

from core.agent_sdk.application.runner import session_registry as registry_module
from core.agent_sdk.application.runner.session_registry import SessionRegistry


class FakeActor:
    """SessionRegistry 实际需要的最小 act 面:is_closed / is_disconnected / start / close。"""

    def __init__(self, **kwargs) -> None:
        self.session_id = kwargs["session_id"]
        self.close_callback = kwargs.get("close_callback")
        self._closed = False
        self._disconnected = False
        self.close_calls = 0
        self.start_calls = 0

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def is_disconnected(self) -> bool:
        return self._disconnected

    async def start(self) -> None:
        self.start_calls += 1

    async def close(self) -> None:
        self.close_calls += 1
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
