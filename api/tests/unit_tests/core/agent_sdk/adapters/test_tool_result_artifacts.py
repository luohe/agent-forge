from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from core.agent_sdk.adapters.tool_result_artifacts import ToolResultArtifactStore


def _transform(
    store: ToolResultArtifactStore,
    result: dict[str, Any],
    *,
    tool_name: str = "query",
) -> dict[str, Any]:
    return asyncio.run(store.transform(result, tool_name=tool_name, tool_use_id="toolu-1"))


def _metadata(result: dict[str, Any]) -> dict[str, Any]:
    assert result["content"][0]["type"] == "text"
    return json.loads(result["content"][0]["text"])


def test_small_result_passes_through_without_creating_files(tmp_path: Path) -> None:
    result = {"content": [{"type": "text", "text": "ok"}], "is_error": False}
    store = ToolResultArtifactStore(tmp_path, session_id="session-1", inline_max_bytes=1024)

    transformed = _transform(store, result)

    assert transformed is result
    assert not (tmp_path / "tool-results").exists()


def test_large_single_json_text_is_saved_verbatim_with_bounded_reference(tmp_path: Path) -> None:
    text = json.dumps({"rows": [{"message": "中文日志" * 20}]}, ensure_ascii=False)
    result = {"content": [{"type": "text", "text": text}]}
    store = ToolResultArtifactStore(
        tmp_path,
        session_id="session-1",
        inline_max_bytes=64,
        preview_max_bytes=32,
    )

    transformed = _transform(store, result)
    metadata = _metadata(transformed)

    artifact = Path(metadata["artifact_path"])
    assert artifact.read_text(encoding="utf-8") == text
    assert metadata["workspace_path"] == artifact.relative_to(tmp_path).as_posix()
    assert metadata["artifact_format"] == "json"
    assert metadata["original_result_bytes"] > 64
    assert metadata["artifact_bytes"] == len(text.encode("utf-8"))
    assert metadata["preview_truncated"] is True
    assert len(metadata["preview"].encode("utf-8")) <= 32
    assert len(json.dumps(transformed, ensure_ascii=False).encode("utf-8")) < 2048
    assert transformed["is_error"] is False


def test_large_multi_block_result_preserves_complete_envelope_and_error(tmp_path: Path) -> None:
    result = {
        "content": [
            {"type": "text", "text": "first" * 20},
            {"type": "text", "text": "second" * 20},
        ],
        "is_error": True,
    }
    store = ToolResultArtifactStore(tmp_path, session_id="session-1", inline_max_bytes=32)

    transformed = _transform(store, result)
    metadata = _metadata(transformed)

    assert json.loads(Path(metadata["artifact_path"]).read_text(encoding="utf-8")) == result
    assert metadata["artifact_format"] == "tool_result_json"
    assert transformed["is_error"] is True


def test_unicode_preview_never_emits_partial_utf8(tmp_path: Path) -> None:
    result = {"content": [{"type": "text", "text": "甲乙丙丁" * 10}]}
    store = ToolResultArtifactStore(
        tmp_path,
        session_id="session-1",
        inline_max_bytes=1,
        preview_max_bytes=5,
    )

    metadata = _metadata(_transform(store, result))

    assert metadata["preview"] == "甲"
    assert metadata["preview_truncated"] is True


def test_small_lone_surrogate_result_passes_through_unchanged(tmp_path: Path) -> None:
    result = {"content": [{"type": "text", "text": "\ud800"}]}
    store = ToolResultArtifactStore(tmp_path, session_id="session-1", inline_max_bytes=1024)

    transformed = _transform(store, result)

    assert transformed is result
    assert not (tmp_path / "tool-results").exists()


def test_large_lone_surrogate_result_uses_lossless_escaped_envelope(tmp_path: Path) -> None:
    result = {"content": [{"type": "text", "text": "\ud800" + "x" * 100}]}
    store = ToolResultArtifactStore(tmp_path, session_id="session-1", inline_max_bytes=8)

    transformed = _transform(store, result)
    metadata = _metadata(transformed)

    assert metadata["artifact_format"] == "tool_result_json"
    assert json.loads(Path(metadata["artifact_path"]).read_text(encoding="utf-8")) == result
    assert metadata["preview"].startswith("\\ud800")
    json.dumps(transformed, ensure_ascii=False).encode("utf-8")


def test_tool_results_symlink_cannot_redirect_artifact_outside_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    (workspace / "tool-results").symlink_to(outside, target_is_directory=True)
    result = {"content": [{"type": "text", "text": "x" * 100}]}
    store = ToolResultArtifactStore(workspace, session_id="session-1", inline_max_bytes=8)

    transformed = _transform(store, result)

    assert transformed["is_error"] is True
    assert list(outside.iterdir()) == []


def test_session_symlink_cannot_redirect_artifact_outside_workspace(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    outside = tmp_path / "outside"
    (workspace / "tool-results").mkdir(parents=True)
    outside.mkdir()
    (workspace / "tool-results" / "session-1").symlink_to(outside, target_is_directory=True)
    result = {"content": [{"type": "text", "text": "x" * 100}]}
    store = ToolResultArtifactStore(workspace, session_id="session-1", inline_max_bytes=8)

    transformed = _transform(store, result)

    assert transformed["is_error"] is True
    assert list(outside.iterdir()) == []


def test_unsafe_session_id_cannot_escape_workspace(tmp_path: Path) -> None:
    result = {"content": [{"type": "text", "text": "x" * 100}]}
    store = ToolResultArtifactStore(tmp_path, session_id="../escape", inline_max_bytes=8)

    metadata = _metadata(_transform(store, result))
    artifact = Path(metadata["artifact_path"])

    assert artifact.is_relative_to(tmp_path)
    assert ".." not in Path(metadata["workspace_path"]).parts
    assert "../escape" not in metadata["workspace_path"]


def test_artifact_write_failure_returns_small_error_instead_of_raw_result(tmp_path: Path) -> None:
    workspace = tmp_path / "not-a-directory"
    workspace.write_text("file", encoding="utf-8")
    result = {"content": [{"type": "text", "text": "sensitive-large-result" * 100}]}
    store = ToolResultArtifactStore(workspace, session_id="session-1", inline_max_bytes=8)

    transformed = _transform(store, result)

    assert transformed["is_error"] is True
    assert "could not be saved" in transformed["content"][0]["text"]
    assert "sensitive-large-result" not in transformed["content"][0]["text"]
    assert len(json.dumps(transformed).encode("utf-8")) < 2048
