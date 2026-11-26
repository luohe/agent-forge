"""Trigger instruction files stay inside the claude config directory."""

from __future__ import annotations

from core.agent_sdk.application.runner.trigger_instruction_store import TriggerInstructionStore


def test_write_read_and_blank_clears(tmp_path) -> None:
    store = TriggerInstructionStore(str(tmp_path))
    assert store.read("s1") is None
    store.write("s1", "  总结本次事件。  ")
    assert store.read("s1") == "总结本次事件。"
    store.write("s1", "  ")
    assert store.read("s1") is None


def test_unsafe_session_id_is_ignored(tmp_path) -> None:
    store = TriggerInstructionStore(str(tmp_path))
    store.write("../outside", "leak")
    store.write("nested/id", "leak")
    assert store.read("../outside") is None
    assert store.read("nested/id") is None
    assert not (tmp_path / "trigger-instructions").exists()
    assert not (tmp_path / "outside").exists()
