from pathlib import Path
from types import SimpleNamespace

import pytest

import core.agent_sdk.adapters.filesystem_workspace_provider as workspace_module
from core.agent_sdk.adapters.filesystem_workspace_provider import (
    FilesystemWorkspaceProvider,
    InvalidWorkspacePath,
    UploadFileUnavailable,
)
from core.agent_sdk.application.contracts import TrustedSessionContext


def trusted_scope() -> TrustedSessionContext:
    return TrustedSessionContext(
        session_id="session-a",
        sdk_session_id=None,
        tenant_id="tenant-a",
        owner_type="account",
        owner_id="owner-a",
        agent_id="agent-a",
        app_id="app-a",
        storage_prefix="server-owned",
    )


class MemoryStorage:
    def load(self, key: str, *, stream: bool = False) -> bytes:
        assert key == "uploads/source"
        return b"hello"


def upload(**overrides):
    values = {
        "id": "file-a",
        "tenant_id": "tenant-a",
        "created_by_role": "account",
        "created_by": "owner-a",
        "key": "uploads/source",
        "name": "notes.txt",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_workspace_rejects_parent_escape(tmp_path: Path) -> None:
    provider = FilesystemWorkspaceProvider(
        MemoryStorage(), lambda _: upload(), root=tmp_path, scope_validator=lambda _: None
    )
    with pytest.raises(InvalidWorkspacePath):
        provider.resolve_relative_path(trusted_scope(), "../tenant-b/secret.txt")


def test_workspace_rejects_app_root_symlink(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "app-a").symlink_to(outside, target_is_directory=True)
    provider = FilesystemWorkspaceProvider(
        MemoryStorage(), lambda _: upload(), root=tmp_path, scope_validator=lambda _: None
    )

    with pytest.raises(InvalidWorkspacePath):
        provider.workspace_root(trusted_scope())


def test_workspace_rejects_symlink_escape(tmp_path: Path) -> None:
    provider = FilesystemWorkspaceProvider(
        MemoryStorage(), lambda _: upload(), root=tmp_path, scope_validator=lambda _: None
    )
    workspace = provider.workspace_root(trusted_scope())
    outside = tmp_path / "outside"
    outside.mkdir()
    (workspace / "link").symlink_to(outside, target_is_directory=True)

    with pytest.raises(InvalidWorkspacePath):
        provider.resolve_relative_path(trusted_scope(), "link/secret.txt")


@pytest.mark.anyio
async def test_prepare_file_validates_owner_chain_and_returns_relative_path(tmp_path: Path) -> None:
    provider = FilesystemWorkspaceProvider(
        MemoryStorage(), lambda _: upload(), root=tmp_path, scope_validator=lambda _: None
    )

    reference = await provider.prepare_file(trusted_scope(), "file-a")

    assert reference.upload_file_id == "file-a"
    assert reference.name == "notes.txt"
    assert reference.workspace_path == "uploads/file-a/notes.txt"
    assert (provider.workspace_root(trusted_scope()) / reference.workspace_path).read_bytes() == b"hello"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "candidate",
    [upload(tenant_id="tenant-b"), upload(created_by="owner-b"), upload(created_by_role="end_user")],
)
async def test_prepare_file_rejects_wrong_owner_chain(tmp_path: Path, candidate) -> None:
    provider = FilesystemWorkspaceProvider(
        MemoryStorage(), lambda _: candidate, root=tmp_path, scope_validator=lambda _: None
    )
    with pytest.raises(UploadFileUnavailable):
        await provider.prepare_file(trusted_scope(), "file-a")


@pytest.mark.anyio
async def test_prepare_file_rejects_symlink_swapped_after_resolution(tmp_path: Path) -> None:
    provider = FilesystemWorkspaceProvider(
        MemoryStorage(), lambda _: upload(), root=tmp_path, scope_validator=lambda _: None
    )
    workspace = provider.workspace_root(trusted_scope())
    outside = tmp_path / "outside"
    outside.mkdir()
    uploads = workspace / "uploads"
    uploads.symlink_to(outside, target_is_directory=True)

    with pytest.raises(InvalidWorkspacePath):
        await provider.prepare_file(trusted_scope(), "file-a")
    assert not (outside / "file-a" / "notes.txt").exists()


@pytest.mark.anyio
@pytest.mark.parametrize("swap_target", ["app_root", "intermediate", "final"])
async def test_prepare_file_rejects_symlink_swap_at_dirfd_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, swap_target: str
) -> None:
    provider = FilesystemWorkspaceProvider(
        MemoryStorage(), lambda _: upload(), root=tmp_path, scope_validator=lambda _: None
    )
    workspace = provider.workspace_root(trusted_scope())
    outside = tmp_path / "outside"
    outside.mkdir()
    original_open = workspace_module.os.open
    swapped = False

    def swapping_open(path, flags, mode=0o777, *, dir_fd=None):
        nonlocal swapped
        if not swapped:
            swapped = True
            if swap_target == "app_root":
                workspace.rmdir()
                workspace.symlink_to(outside, target_is_directory=True)
            elif swap_target == "intermediate":
                (workspace / "uploads").symlink_to(outside, target_is_directory=True)
            else:
                target_dir = workspace / "uploads" / "file-a"
                target_dir.mkdir(parents=True)
                (target_dir / "notes.txt").symlink_to(outside / "secret.txt")
        return original_open(path, flags, mode, dir_fd=dir_fd)

    monkeypatch.setattr(workspace_module.os, "open", swapping_open)
    with pytest.raises(InvalidWorkspacePath):
        await provider.prepare_file(trusted_scope(), "file-a")
    assert not (outside / "secret.txt").exists()
    assert not (outside / "file-a" / "notes.txt").exists()


@pytest.mark.anyio
async def test_prepare_file_revalidates_scope_before_external_operations(tmp_path: Path) -> None:
    validations: list[str] = []
    provider = FilesystemWorkspaceProvider(
        MemoryStorage(),
        lambda _: upload(),
        root=tmp_path,
        scope_validator=lambda context: validations.append(context.session_id),
    )

    await provider.prepare_file(trusted_scope(), "file-a")

    assert len(validations) >= 4


@pytest.mark.anyio
async def test_prepare_file_rejects_unsafe_filename(tmp_path: Path) -> None:
    provider = FilesystemWorkspaceProvider(
        MemoryStorage(), lambda _: upload(name="../../secret.txt"), root=tmp_path, scope_validator=lambda _: None
    )
    with pytest.raises(InvalidWorkspacePath):
        await provider.prepare_file(trusted_scope(), "file-a")
