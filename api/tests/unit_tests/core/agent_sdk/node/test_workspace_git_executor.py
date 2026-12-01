from __future__ import annotations

import asyncio
import functools
import json
import os
import re
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from core.agent_sdk.node.workspace import git_executor, url_import
from core.agent_sdk.node.workspace.git_auth import temporary_git_auth
from core.agent_sdk.node.workspace.git_command import (
    GitCommandError,
    GitCommandResult,
    GitCommandRunner,
    GitCommandTimeoutError,
)
from core.agent_sdk.node.workspace.git_executor import run_workspace_git
from core.agent_sdk.node.workspace.git_repository import GitRepositoryError, validate_repository
from core.agent_sdk.node.workspace.url_import import ImportLimits

REMOTE = "https://git.example.test/project.git"
SECRET = "workspace-git-token-must-not-leak"
SSH_INPUT_URL = "ssh://git@Coding.Example:22/group/repo.git"
SSH_CANONICAL_URL = "ssh://git@coding.example/group/repo.git"
SSH_PRIVATE_KEY_BODY = "cHJpdmF0ZS1rZXk="
SSH_PRIVATE_KEY = f"-----BEGIN OPENSSH PRIVATE KEY-----\n{SSH_PRIVATE_KEY_BODY}\n-----END OPENSSH PRIVATE KEY-----\n"
SSH_PROXY_SECRET = "workspace-ssh-proxy-secret-must-not-leak"
SSH_PROXY_URL = f"http://proxy-user:{SSH_PROXY_SECRET}@proxy.internal:3128"


def async_test(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        asyncio.run(function(*args, **kwargs))

    return wrapper


def git(repo: Path, *args: str, input_text: str | None = None) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input_text,
        text=True,
        capture_output=True,
        check=True,
        env={"PATH": os.environ.get("PATH", ""), "HOME": str(repo), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    return completed.stdout.strip()


def commit_file(repo: Path, name: str, content: str, message: str) -> str:
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    git(repo, "add", name)
    git(repo, "-c", "user.name=Git Tests", "-c", "user.email=git-tests@example.test", "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def make_remote(tmp_path: Path) -> tuple[Path, Path]:
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init", "-b", "main")
    git(source, "config", "user.email", "git-tests@example.test")
    git(source, "config", "user.name", "Git Tests")
    commit_file(source, "README.md", "initial\n", "initial")
    git(source, "branch", "feature")
    git(source, "tag", "v1.0")
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "clone", "--bare", str(source), str(remote)], check=True, capture_output=True)
    git(source, "remote", "add", "origin", str(remote))
    return source, remote


class LocalRemoteRunner:
    """Map only the test remote URL to a temporary bare repo using child-env config."""

    def __init__(self, remote: Path, remote_url: str = REMOTE) -> None:
        self.remote = remote
        self.remote_url = remote_url
        self.delegate = GitCommandRunner()
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    async def run(self, argv, **kwargs) -> GitCommandResult:
        if "-C" in argv:
            command_index = argv.index("-C")
            repository = Path(argv[command_index + 1]).absolute()
            assert argv[command_index - 2:command_index] == ["-c", f"safe.directory={repository}"], argv
        env = dict(kwargs.get("env") or {})
        env.update(
            {
                "GIT_CONFIG_COUNT": "2",
                "GIT_CONFIG_KEY_0": f"url.{self.remote}.insteadOf",
                "GIT_CONFIG_VALUE_0": self.remote_url,
                "GIT_CONFIG_KEY_1": "protocol.file.allow",
                "GIT_CONFIG_VALUE_1": "always",
            }
        )
        kwargs["env"] = env
        self.calls.append((list(argv), dict(env)))
        return await self.delegate.run(argv, **kwargs)


class LocalSshRemoteRunner(LocalRemoteRunner):
    """Fake SSH auth over local file Git; executor flow only, not real SSH transport acceptance."""

    def __init__(self, remote: Path) -> None:
        super().__init__(remote, SSH_CANONICAL_URL)
        self.preflight_calls: list[tuple[list[str], dict]] = []

    async def run(self, argv, **kwargs) -> GitCommandResult:
        if argv[0] == "/usr/bin/ssh-keygen":
            self.preflight_calls.append((list(argv), dict(kwargs)))
            return GitCommandResult(b"ssh-ed25519 public-key-output-must-be-discarded\n")
        return await super().run(argv, **kwargs)


def limits(**values) -> ImportLimits:
    options = {
        "max_archive_bytes": 1024,
        "max_extracted_bytes": 4 * 1024 * 1024,
        "max_files": 2000,
        "idle_seconds": 2,
        "disk_min_free_bytes": 0,
    }
    options.update(values)
    return ImportLimits(**options)


def options(tmp_path: Path, remote_repo: Path, **values):
    data_path = tmp_path / "node"
    (data_path / "workspace").mkdir(parents=True, exist_ok=True)
    settings = {
        "data_path": data_path,
        "operation": "clone",
        "path": "repo",
        "url": REMOTE,
        "remote": "origin",
        "ref": None,
        "branch": None,
        "allow_push": False,
        "auth": {"type": "basic", "username": "git-user", "secret": SECRET},
        "credential_ref_id": "credential-1",
        "tool_use_id": "tool-clone",
        "proxy_url": "http://proxy.internal:3128",
        "limits": limits(),
        "serving": True,
        "app_id": "app-1",
        "runtime_role": "preview",
        "command_runner": LocalRemoteRunner(remote_repo),
        "disk_free": lambda _: 1024**3,
    }
    settings.update(values)
    return settings


def ssh_options(tmp_path: Path, remote_repo: Path, **values):
    runner = values.pop("command_runner", None) or LocalSshRemoteRunner(remote_repo)
    settings = options(tmp_path, remote_repo, command_runner=runner)
    settings.update(
        {
            "url": SSH_INPUT_URL,
            "auth": {"type": "ssh_key", "private_key": SSH_PRIVATE_KEY},
            "proxy_url": SSH_PROXY_URL,
        }
    )
    settings.update(values)
    return settings


def assert_recursive_secrets_absent(value, secrets: tuple[str, ...]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            assert_recursive_secrets_absent(key, secrets)
            assert_recursive_secrets_absent(item, secrets)
    elif isinstance(value, (list, tuple)):
        for item in value:
            assert_recursive_secrets_absent(item, secrets)
    elif isinstance(value, bytes):
        for secret in secrets:
            assert secret.encode() not in value
    elif isinstance(value, str):
        for secret in secrets:
            assert secret not in value


async def collect(settings) -> list[dict]:
    return [event async for event in run_workspace_git(**settings)]


def result(events: list[dict]) -> str:
    assert events[-1]["type"] == "result"
    return events[-1]["content"][0]["text"]


def assert_success(events: list[dict], operation: str) -> str:
    assert events[-1]["is_error"] is False, result(events)
    text = result(events)
    assert f"operation={operation}" in text
    assert "result=success" in text
    assert SECRET not in json.dumps(events)
    assert REMOTE not in text
    return text


@async_test
async def test_clone_preserves_history_remote_branches_tags_and_secrets_stay_out(tmp_path: Path) -> None:
    _, remote = make_remote(tmp_path)
    settings = options(tmp_path, remote)
    events = await collect(settings)

    text = assert_success(events, "clone")
    assert re.search(r"^files=[1-9]\d*$", text, re.MULTILINE)
    assert re.search(r"^bytes=[1-9]\d*$", text, re.MULTILINE)
    assert re.search(r"^head=[0-9a-f]{40}$", text, re.MULTILINE)
    repo = tmp_path / "node/workspace/repo"
    assert (repo / ".git").is_dir()
    assert git(repo, "rev-list", "--count", "HEAD") == "1"
    assert set(git(repo, "branch", "-r", "--format=%(refname:short)").splitlines()) == {
        "origin",
        "origin/feature",
        "origin/main",
    }
    assert git(repo, "tag", "--list") == "v1.0"
    assert git(repo, "config", "--get", "remote.origin.url") == REMOTE
    binding = json.loads((tmp_path / "node/import-results/git-repositories").glob("*").__next__().read_text())
    assert binding == {"path": "repo", "origin_url": REMOTE, "credential_ref_id": "credential-1"}
    for argv, env in settings["command_runner"].calls:
        assert SECRET not in argv
        assert SECRET not in " ".join(argv)
        assert SECRET in env.values()
    for path in (tmp_path / "node").rglob("*"):
        if path.is_file() and path.suffix in {".json", ".sample", ".config"}:
            assert SECRET.encode() not in path.read_bytes()
    assert not list((tmp_path / "node/import-staging").iterdir())
    assert not list((tmp_path / "node/import-results/locks").iterdir())


@async_test
@pytest.mark.parametrize("ref", ["v1.0", "feature", "COMMIT"])
async def test_clone_optional_tag_branch_and_commit_check_out_requested_ref(tmp_path: Path, ref: str) -> None:
    source, remote = make_remote(tmp_path)
    if ref == "COMMIT":
        ref = git(source, "rev-parse", "HEAD")
    events = await collect(options(tmp_path, remote, ref=ref))
    assert_success(events, "clone")
    repo = tmp_path / "node/workspace/repo"
    assert git(repo, "rev-parse", "HEAD") == git(remote, "rev-parse", ref)
    assert git(repo, "status", "--porcelain") == ""


@async_test
async def test_branch_ref_clone_creates_tracking_branch_for_subsequent_pull(tmp_path: Path) -> None:
    source, remote = make_remote(tmp_path)
    git(source, "checkout", "feature")
    commit_file(source, "feature.txt", "first\n", "feature update")
    git(source, "push", "origin", "feature")
    runner = LocalRemoteRunner(remote)

    cloned = await collect(options(tmp_path, remote, ref="feature", command_runner=runner))
    assert_success(cloned, "clone")
    repo = tmp_path / "node/workspace/repo"
    assert git(repo, "branch", "--show-current") == "feature"
    assert git(repo, "rev-parse", "--abbrev-ref", "@{upstream}") == "origin/feature"

    new_head = commit_file(source, "feature.txt", "second\n", "feature pull")
    git(source, "push", "origin", "feature")
    pulled = await collect(
        options(tmp_path, remote, operation="pull", tool_use_id="feature-pull", command_runner=runner)
    )
    assert_success(pulled, "pull")
    assert git(repo, "rev-parse", "HEAD") == new_head


@async_test
async def test_clone_hands_repository_and_new_parents_to_container_uid(tmp_path: Path, monkeypatch) -> None:
    _, remote = make_remote(tmp_path)
    calls = []

    def record_tree(path: Path, uid: int) -> None:
        calls.append(("tree", path, uid))

    def record_paths(paths, uid: int) -> None:
        calls.append(("parents", tuple(paths), uid))

    monkeypatch.setattr(git_executor, "chown_tree", record_tree)
    monkeypatch.setattr(git_executor, "chown_paths", record_paths)
    monkeypatch.setattr(git_executor.os, "fchown", lambda *_args: None)

    events = await collect(
        options(
            tmp_path,
            remote,
            path="nested/group/repo",
            container_uid=1001,
        )
    )

    assert_success(events, "clone")
    assert calls[0][0] == "tree"
    assert calls[0][1].name == "repository"
    assert calls[0][2] == 1001
    assert calls[1] == (
        "parents",
        (
            tmp_path / "node/workspace/nested",
            tmp_path / "node/workspace/nested/group",
        ),
        1001,
    )
    assert (tmp_path / "node/workspace/nested/group/repo/.git").is_dir()


@async_test
async def test_clone_ownership_failure_does_not_land_or_bind_repository(tmp_path: Path, monkeypatch) -> None:
    _, remote = make_remote(tmp_path)

    def fail_chown(path: Path, uid: int) -> None:
        raise PermissionError("simulated chown failure")

    monkeypatch.setattr(git_executor, "chown_tree", fail_chown)

    events = await collect(options(tmp_path, remote, container_uid=1001))

    assert result(events) == git_executor.GIT_INCOMPLETE_TEXT
    assert not (tmp_path / "node/workspace/repo").exists()
    assert not list((tmp_path / "node/import-results/git-repositories").glob("*"))


@async_test
async def test_clone_rechowns_parent_directories_recreated_before_landing(tmp_path: Path, monkeypatch) -> None:
    _, remote = make_remote(tmp_path)
    directory_calls = []
    fchown_calls = []

    def remove_created_parents(_repository: Path, parents: list[Path], _uid: int) -> None:
        for parent in sorted(parents, key=lambda path: len(path.parts), reverse=True):
            parent.rmdir()

    monkeypatch.setattr(git_executor, "_chown_clone_output", remove_created_parents)
    monkeypatch.setattr(
        url_import,
        "chown_directory",
        lambda path, uid: directory_calls.append((path, uid)),
    )
    monkeypatch.setattr(git_executor.os, "fchown", lambda *args: fchown_calls.append(args))

    events = await collect(
        options(
            tmp_path,
            remote,
            path="nested/group/repo",
            container_uid=1001,
        )
    )

    assert_success(events, "clone")
    assert directory_calls == [
        (tmp_path / "node/workspace/nested", 1001),
        (tmp_path / "node/workspace/nested/group", 1001),
    ]
    assert len(fchown_calls) == 1
    assert fchown_calls[0][1:] == (1001, 1001)
    assert (tmp_path / "node/workspace/nested/group/repo/.git").is_dir()


@async_test
async def test_fetch_and_pull_restore_repository_ownership(tmp_path: Path, monkeypatch) -> None:
    source, remote = make_remote(tmp_path)
    runner = LocalRemoteRunner(remote)
    await collect(options(tmp_path, remote, command_runner=runner))
    repo = tmp_path / "node/workspace/repo"
    new_head = commit_file(source, "remote.txt", "from remote\n", "remote update")
    git(source, "push", "origin", "main")
    calls = []
    monkeypatch.setattr(git_executor, "chown_tree", lambda path, uid: calls.append((path, uid)))

    fetched = await collect(
        options(
            tmp_path,
            remote,
            operation="fetch",
            tool_use_id="tool-fetch",
            command_runner=runner,
            container_uid=1001,
        )
    )
    pulled = await collect(
        options(
            tmp_path,
            remote,
            operation="pull",
            tool_use_id="tool-pull",
            command_runner=runner,
            container_uid=1001,
        )
    )

    assert_success(fetched, "fetch")
    assert_success(pulled, "pull")
    assert git(repo, "rev-parse", "HEAD") == new_head
    assert calls == [(repo, 1001), (repo, 1001)]


@async_test
@pytest.mark.parametrize("operation", ["fetch", "pull"])
async def test_fetch_and_pull_restore_ownership_after_command_failure(
    tmp_path: Path, monkeypatch, operation: str
) -> None:
    _, remote = make_remote(tmp_path)
    await collect(options(tmp_path, remote))
    repo = tmp_path / "node/workspace/repo"
    calls = []

    original_run = git_executor._run_with_progress

    async def fail_remote(runner, argv, *args, **kwargs):
        if operation in argv:
            (repo / "partial.txt").write_text("partial")
            raise GitCommandError(1, reason="network_failed")
        return await original_run(runner, argv, *args, **kwargs)

    monkeypatch.setattr(git_executor, "_run_with_progress", fail_remote)
    monkeypatch.setattr(git_executor, "chown_tree", lambda path, uid: calls.append((path, uid)))

    events = await collect(
        options(
            tmp_path,
            remote,
            operation=operation,
            tool_use_id=f"failed-{operation}",
            container_uid=1001,
        )
    )

    assert result(events) == git_executor.GIT_NETWORK_FAILED_TEXT
    assert calls == [(repo, 1001)]
    assert (repo / "partial.txt").read_text() == "partial"


@async_test
async def test_pull_rejected_before_remote_start_does_not_chown_repository(tmp_path: Path, monkeypatch) -> None:
    _, remote = make_remote(tmp_path)
    runner = LocalRemoteRunner(remote)
    await collect(options(tmp_path, remote, command_runner=runner))
    repo = tmp_path / "node/workspace/repo"
    (repo / "dirty.txt").write_text("dirty")
    calls = []
    monkeypatch.setattr(git_executor, "chown_tree", lambda path, uid: calls.append((path, uid)))

    events = await collect(
        options(
            tmp_path,
            remote,
            operation="pull",
            tool_use_id="dirty-no-chown",
            container_uid=1001,
            command_runner=runner,
        )
    )

    assert result(events) == git_executor.GIT_INCOMPLETE_TEXT
    assert calls == []
    status_command = next(argv for argv, _ in runner.calls if "status" in argv)
    assert "--no-optional-locks" in status_command
    assert status_command.index("--no-optional-locks") < status_command.index("-C")
    assert "--porcelain=v1" in status_command


@async_test
async def test_fetch_ownership_failure_after_git_failure_returns_incomplete(tmp_path: Path, monkeypatch) -> None:
    _, remote = make_remote(tmp_path)
    await collect(options(tmp_path, remote))

    original_run = git_executor._run_with_progress

    async def fail_fetch(runner, argv, *args, **kwargs):
        if "fetch" in argv:
            raise GitCommandError(1, reason="network_failed")
        return await original_run(runner, argv, *args, **kwargs)

    def fail_handoff(_path: Path, _uid: int) -> None:
        raise PermissionError("simulated chown failure")

    monkeypatch.setattr(git_executor, "_run_with_progress", fail_fetch)
    monkeypatch.setattr(git_executor, "chown_tree", fail_handoff)

    events = await collect(
        options(tmp_path, remote, operation="fetch", tool_use_id="handoff-failed", container_uid=1001)
    )

    assert result(events) == git_executor.GIT_INCOMPLETE_TEXT


@async_test
async def test_cancelled_fetch_restores_ownership_before_propagating_cancellation(tmp_path: Path, monkeypatch) -> None:
    _, remote = make_remote(tmp_path)
    await collect(options(tmp_path, remote))
    repo = tmp_path / "node/workspace/repo"
    started = asyncio.Event()
    calls = []

    original_run = git_executor._run_with_progress

    async def blocking_fetch(runner, argv, *args, **kwargs):
        if "fetch" in argv:
            started.set()
            await asyncio.Event().wait()
        return await original_run(runner, argv, *args, **kwargs)

    monkeypatch.setattr(git_executor, "_run_with_progress", blocking_fetch)
    monkeypatch.setattr(git_executor, "chown_tree", lambda path, uid: calls.append((path, uid)))
    stream = run_workspace_git(
        **options(
            tmp_path,
            remote,
            operation="fetch",
            tool_use_id="cancel-fetch",
            container_uid=1001,
        )
    )
    assert (await anext(stream))["type"] == "progress"
    pending = asyncio.create_task(anext(stream))
    await asyncio.wait_for(started.wait(), 1)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending

    assert calls == [(repo, 1001)]
    assert not list((tmp_path / "node/import-results/locks").iterdir())


@async_test
async def test_fetch_ls_remote_clean_pull_and_controlled_push(tmp_path: Path) -> None:
    source, remote = make_remote(tmp_path)
    runner = LocalRemoteRunner(remote)
    base = options(tmp_path, remote, command_runner=runner)
    await collect(base)
    repo = tmp_path / "node/workspace/repo"
    old_head = git(repo, "rev-parse", "HEAD")
    new_head = commit_file(source, "remote.txt", "from remote\n", "remote update")
    git(source, "push", "origin", "main")

    fetch = await collect(options(tmp_path, remote, operation="fetch", tool_use_id="tool-fetch", command_runner=runner))
    assert_success(fetch, "fetch")
    assert git(repo, "rev-parse", "HEAD") == old_head
    assert git(repo, "rev-parse", "origin/main") == new_head

    listed = await collect(
        options(tmp_path, remote, operation="ls_remote", tool_use_id="tool-list", command_runner=runner)
    )
    list_text = assert_success(listed, "ls_remote")
    assert "refs=3" in list_text
    assert "truncated=false" in list_text
    assert "refs/heads/main" in list_text
    assert "refs/tags/v1.0" in list_text

    pulled = await collect(options(tmp_path, remote, operation="pull", tool_use_id="tool-pull", command_runner=runner))
    assert_success(pulled, "pull")
    assert git(repo, "rev-parse", "HEAD") == new_head

    denied = await collect(
        options(
            tmp_path,
            remote,
            operation="push",
            branch="agent-result",
            allow_push=False,
            tool_use_id="tool-push-denied",
            command_runner=runner,
        )
    )
    assert result(denied) == git_executor.GIT_DENIED_TEXT
    git(
        repo,
        "-c",
        "user.name=Git Tests",
        "-c",
        "user.email=git-tests@example.test",
        "tag",
        "-a",
        "local-only",
        "-m",
        "must not follow the push",
    )
    git(repo, "config", "push.followTags", "true")
    pushed = await collect(
        options(
            tmp_path,
            remote,
            operation="push",
            branch="agent-result",
            allow_push=True,
            tool_use_id="tool-push",
            command_runner=runner,
        )
    )
    assert_success(pushed, "push")
    assert "branch=agent-result" in result(pushed)
    assert git(remote, "rev-parse", "refs/heads/agent-result") == new_head
    assert git(remote, "tag", "--list") == "v1.0"
    push_argv = next(argv for argv, _ in runner.calls if "push" in argv)
    assert "HEAD:refs/heads/agent-result" in push_argv
    assert "--no-force" in push_argv
    assert "--no-follow-tags" in push_argv
    assert "--recurse-submodules=no" in push_argv
    assert "--no-verify" in push_argv
    assert not any("force" in value and value != "--no-force" for value in push_argv)


@async_test
async def test_pull_rejects_dirty_and_non_fast_forward_without_reset(tmp_path: Path) -> None:
    source, remote = make_remote(tmp_path)
    runner = LocalRemoteRunner(remote)
    await collect(options(tmp_path, remote, command_runner=runner))
    repo = tmp_path / "node/workspace/repo"
    (repo / "local.txt").write_text("keep me")
    dirty = await collect(options(tmp_path, remote, operation="pull", tool_use_id="dirty", command_runner=runner))
    assert result(dirty) == git_executor.GIT_INCOMPLETE_TEXT
    assert (repo / "local.txt").read_text() == "keep me"
    (repo / "local.txt").unlink()

    remote_head = commit_file(source, "diverged.txt", "remote\n", "remote divergence")
    git(source, "push", "origin", "main")
    await collect(options(tmp_path, remote, operation="fetch", tool_use_id="fetch-div", command_runner=runner))
    local_head = commit_file(repo, "local.txt", "local\n", "local divergence")
    rejected = await collect(options(tmp_path, remote, operation="pull", tool_use_id="non-ff", command_runner=runner))
    assert result(rejected) == git_executor.GIT_INCOMPLETE_TEXT
    assert git(repo, "rev-parse", "HEAD") == local_head
    assert git(remote, "rev-parse", "main") == remote_head
    assert (repo / "local.txt").read_text() == "local\n"


@async_test
@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("url.https://elsewhere.invalid/.insteadOf", REMOTE),
        ("remote.origin.pushurl", "https://elsewhere.invalid/project.git"),
        ("credential.helper", "!echo secret"),
        ("core.hooksPath", "/tmp/hooks"),
        ("filter.bad.process", "arbitrary-command"),
        ("core.worktree", "../outside"),
        ("include.path", "../outside-config"),
    ],
)
async def test_dangerous_local_config_is_rejected_before_remote_operation(tmp_path: Path, key: str, value: str) -> None:
    _, remote = make_remote(tmp_path)
    runner = LocalRemoteRunner(remote)
    await collect(options(tmp_path, remote, command_runner=runner))
    repo = tmp_path / "node/workspace/repo"
    git(repo, "config", "--local", key, value)
    runner.calls.clear()
    events = await collect(options(tmp_path, remote, operation="fetch", tool_use_id="guard", command_runner=runner))
    assert result(events) == git_executor.GIT_REPOSITORY_MISMATCH_TEXT
    assert not any("fetch" in argv for argv, _ in runner.calls)


@async_test
async def test_origin_url_path_credential_and_symlink_binding_are_enforced(tmp_path: Path) -> None:
    _, remote = make_remote(tmp_path)
    runner = LocalRemoteRunner(remote)
    await collect(options(tmp_path, remote, command_runner=runner))
    repo = tmp_path / "node/workspace/repo"

    wrong_url = await collect(
        options(
            tmp_path,
            remote,
            operation="fetch",
            url="https://git.example.test/other.git",
            tool_use_id="wrong-url",
            command_runner=runner,
        )
    )
    assert result(wrong_url) == git_executor.GIT_REPOSITORY_MISMATCH_TEXT
    wrong_credential = await collect(
        options(
            tmp_path,
            remote,
            operation="fetch",
            credential_ref_id="credential-2",
            tool_use_id="wrong-credential",
            command_runner=runner,
        )
    )
    assert result(wrong_credential) == git_executor.GIT_REPOSITORY_MISMATCH_TEXT
    (repo / "escape").symlink_to(tmp_path / "source")
    symlinked = await collect(
        options(tmp_path, remote, operation="fetch", tool_use_id="symlink", command_runner=runner)
    )
    assert result(symlinked) == git_executor.GIT_REPOSITORY_MISMATCH_TEXT


@async_test
@pytest.mark.parametrize(
    "overrides",
    [
        {"url": "file:///tmp/repo.git"},
        {"url": "https://user:secret@git.example.test/project.git"},
        {"url": "https://git.example.test/project.git?token=secret"},
        {"url": "https://git.example.test/project.git#fragment"},
        {"ref": "--upload-pack=arbitrary"},
        {"ref": "bad..ref"},
        {"remote": "upstream"},
        {"operation": "push", "branch": "--force", "allow_push": True},
        {"operation": "push", "branch": "main:delete", "allow_push": True},
        {"operation": "push", "branch": "invalid.", "allow_push": True},
        {"operation": "unknown"},
    ],
)
async def test_invalid_urls_refs_branches_remote_and_operation_are_rejected(tmp_path: Path, overrides) -> None:
    _, remote = make_remote(tmp_path)
    runner = LocalRemoteRunner(remote)
    events = await collect(options(tmp_path, remote, command_runner=runner, **overrides))
    assert result(events) == git_executor.GIT_INVALID_TEXT
    assert not (tmp_path / "node/workspace/repo").exists()
    assert runner.calls == []


@async_test
async def test_clone_symlink_and_quota_failures_leave_no_target_or_staging(tmp_path: Path) -> None:
    source, remote = make_remote(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("outside")
    (source / "escape").symlink_to(outside)
    git(source, "add", "escape")
    git(source, "commit", "-m", "add symlink")
    git(source, "push", "origin", "main")
    symlinked = await collect(options(tmp_path, remote))
    assert symlinked[-1]["is_error"] is True
    assert not (tmp_path / "node/workspace/repo").exists()

    (source / "escape").unlink()
    git(source, "add", "escape")
    git(source, "commit", "-m", "remove symlink")
    git(source, "push", "origin", "main")
    too_large = await collect(options(tmp_path, remote, tool_use_id="too-large", limits=limits(max_extracted_bytes=16)))
    assert result(too_large) == git_executor.GIT_TOO_LARGE_TEXT
    assert not (tmp_path / "node/workspace/repo").exists()
    assert not list((tmp_path / "node/import-staging").iterdir())
    assert not list((tmp_path / "node/import-results/locks").iterdir())


@async_test
async def test_ls_remote_is_capped_at_200_refs(tmp_path: Path) -> None:
    _, remote = make_remote(tmp_path)
    runner = LocalRemoteRunner(remote)
    await collect(options(tmp_path, remote, command_runner=runner))
    head = git(remote, "rev-parse", "HEAD")
    updates = "".join(f"create refs/heads/topic-{index:03d} {head}\n" for index in range(205))
    git(remote, "update-ref", "--stdin", input_text=updates)
    events = await collect(
        options(tmp_path, remote, operation="ls_remote", tool_use_id="list-cap", command_runner=runner)
    )
    text = assert_success(events, "ls_remote")
    assert "refs=200" in text
    assert "truncated=true" in text
    assert "topic-197" in text
    assert "topic-198" not in text


@async_test
async def test_askpass_file_has_no_secret_and_enforces_proxy_tls_and_no_redirects(tmp_path: Path) -> None:
    async with temporary_git_auth(
        tmp_path,
        {"type": "basic", "username": "git-user", "secret": SECRET},
        "http://proxy.internal:3128",
    ) as auth:
        script = Path(auth.env["GIT_ASKPASS"])
        assert stat.S_IMODE(script.stat().st_mode) == 0o700
        assert SECRET not in script.read_text()
        username = subprocess.run([script, "Username:"], env=auth.env, capture_output=True, text=True, check=True)
        password = subprocess.run([script, "Password:"], env=auth.env, capture_output=True, text=True, check=True)
        assert username.stdout.strip() == "git-user"
        assert password.stdout.strip() == SECRET
        assert auth.env["GIT_TERMINAL_PROMPT"] == "0"
        assert "http.proxy=http://proxy.internal:3128" in auth.config
        assert "http.sslVerify=true" in auth.config
        assert "http.followRedirects=false" in auth.config
    assert not script.exists()


@async_test
async def test_truncated_local_config_is_rejected(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)

    async def truncated_config(argv):
        if "--name-only" in argv:
            return GitCommandResult(b"core.bare\x00", stdout_truncated=True)
        if "remote.origin.url" in argv:
            return GitCommandResult(REMOTE.encode() + b"\n")
        return GitCommandResult(b"+refs/heads/*:refs/remotes/origin/*\n")

    with pytest.raises(GitRepositoryError):
        await validate_repository(repo, truncated_config, limits())


@async_test
async def test_successful_clone_survives_closing_stream_at_terminal_result(tmp_path: Path) -> None:
    _, remote = make_remote(tmp_path)
    stream = run_workspace_git(**options(tmp_path, remote))
    events = []
    async for event in stream:
        events.append(event)
        if event["type"] == "result":
            break
    assert_success(events, "clone")

    await stream.aclose()

    assert (tmp_path / "node/workspace/repo/.git").is_dir()
    assert len(list((tmp_path / "node/import-results/git-repositories").glob("*.json"))) == 1


@async_test
async def test_clone_replay_and_cancel_clean_staging_and_release_locks(tmp_path: Path) -> None:
    _, remote = make_remote(tmp_path)
    settings = options(tmp_path, remote)
    first = await collect(settings)
    assert_success(first, "clone")

    class NoFurtherCommands(LocalRemoteRunner):
        async def run(self, argv, **kwargs):
            raise AssertionError("successful clone must replay without Git commands")

    replay = await collect(options(tmp_path, remote, command_runner=NoFurtherCommands(remote)))
    assert result(replay) == result(first)
    assert len(replay) == 1

    replay_repo = tmp_path / "node/workspace/repo"
    (replay_repo / ".git").rename(replay_repo / "git-real")
    (replay_repo / ".git").symlink_to(replay_repo / "git-real", target_is_directory=True)
    tampered = await collect(options(tmp_path, remote, command_runner=NoFurtherCommands(remote)))
    assert result(tampered) == git_executor.GIT_REPOSITORY_MISMATCH_TEXT

    class BlockingRunner(LocalRemoteRunner):
        def __init__(self, remote_path: Path) -> None:
            super().__init__(remote_path)
            self.started = asyncio.Event()

        async def run(self, argv, **kwargs):
            if "clone" in argv:
                self.started.set()
                await asyncio.Event().wait()
            return await super().run(argv, **kwargs)

    blocking = BlockingRunner(remote)
    stream = run_workspace_git(**options(tmp_path, remote, path="cancelled", command_runner=blocking))
    assert (await anext(stream))["type"] == "progress"
    pending = asyncio.create_task(anext(stream))
    await asyncio.wait_for(blocking.started.wait(), 1)
    conflict = await collect(options(tmp_path, remote, path="cancelled", tool_use_id="other-tool"))
    assert result(conflict) == git_executor.GIT_IN_PROGRESS_TEXT
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert not (tmp_path / "node/workspace/cancelled").exists()
    assert not list((tmp_path / "node/import-staging").iterdir())
    assert not list((tmp_path / "node/import-results/locks").iterdir())


@async_test
async def test_command_idle_timeout_and_cancellation_kill_process_group(tmp_path: Path) -> None:
    runner = GitCommandRunner()
    with pytest.raises(GitCommandTimeoutError):
        await runner.run([sys.executable, "-c", "import time; time.sleep(5)"], idle_seconds=0.05)

    child_pid = tmp_path / "child.pid"
    child_ready = tmp_path / "child.ready"
    child_code = (
        "import pathlib,signal,time;"
        "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
        f"pathlib.Path({str(child_ready)!r}).write_text('ready');"
        "time.sleep(30)"
    )
    script = (
        "import subprocess,sys,time,pathlib;"
        f"child=subprocess.Popen([sys.executable,'-c',{child_code!r}]);"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid));"
        "print('ready',flush=True);time.sleep(30)"
    )
    ready = asyncio.Event()
    task = asyncio.create_task(runner.run([sys.executable, "-c", script], idle_seconds=5, on_activity=ready.set))
    await asyncio.wait_for(ready.wait(), 1)
    while not child_pid.exists() or not child_ready.exists():
        await asyncio.sleep(0.01)
    pid = int(child_pid.read_text())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.02)
    else:
        pytest.fail("child process survived process-group cancellation")


@async_test
async def test_cancellation_kills_surviving_group_after_leader_has_exited(tmp_path: Path) -> None:
    runner = GitCommandRunner()
    child_pid = tmp_path / "orphan-child.pid"
    child_ready = tmp_path / "orphan-child.ready"
    leader_pid = tmp_path / "leader.pid"
    child_code = (
        "import pathlib,signal,time;"
        "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
        f"pathlib.Path({str(child_ready)!r}).write_text('ready');"
        "time.sleep(30)"
    )
    script = (
        "import os,pathlib,subprocess,sys;"
        f"pathlib.Path({str(leader_pid)!r}).write_text(str(os.getpid()));"
        f"child=subprocess.Popen([sys.executable,'-c',{child_code!r}]);"
        f"pathlib.Path({str(child_pid)!r}).write_text(str(child.pid));"
        "print('ready',flush=True)"
    )
    ready = asyncio.Event()
    task = asyncio.create_task(runner.run([sys.executable, "-c", script], idle_seconds=5, on_activity=ready.set))
    await asyncio.wait_for(ready.wait(), 1)
    while not child_pid.exists() or not child_ready.exists() or not leader_pid.exists():
        await asyncio.sleep(0.01)
    pid = int(child_pid.read_text())
    leader = int(leader_pid.read_text())
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline:
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(leader)], capture_output=True, text=True).stdout.strip()
        if not state or state.startswith("Z"):
            break
        await asyncio.sleep(0.01)
    else:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        pytest.fail("test leader did not exit")
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.02)
    else:
        os.kill(pid, signal.SIGKILL)
        pytest.fail("child survived group cleanup after its leader had exited")


@async_test
async def test_command_classifies_authentication_failure_without_exposing_stderr() -> None:
    runner = GitCommandRunner()
    script = (
        "import sys;"
        f"sys.stderr.write('remote: HTTP Basic: Access denied\\nfatal: Authentication failed: {SECRET}\\n');"
        "sys.exit(128)"
    )
    with pytest.raises(GitCommandError) as caught:
        await runner.run([sys.executable, "-c", script])
    assert caught.value.returncode == 128
    assert caught.value.reason == "authentication_failed"
    assert str(caught.value) == "git command failed"
    assert SECRET not in str(caught.value)


@async_test
async def test_authentication_failure_returns_fixed_actionable_text(tmp_path: Path) -> None:
    class AuthenticationFailedRunner:
        async def run(self, argv, **kwargs):
            raise GitCommandError(128, reason="authentication_failed")

    events = await collect(options(tmp_path, tmp_path / "unused", command_runner=AuthenticationFailedRunner()))
    assert result(events) == git_executor.GIT_AUTH_FAILED_TEXT
    assert SECRET not in result(events)
    assert not (tmp_path / "node/workspace/repo").exists()


@async_test
@pytest.mark.parametrize("reason", ["ssh_authentication_failed", "ssh_network_failed"])
async def test_https_executor_does_not_map_ssh_reasons_from_legacy_runners(tmp_path: Path, reason: str) -> None:
    class LegacyRunner:
        async def run(self, argv, **kwargs):
            raise GitCommandError(128, reason=reason)

    events = await collect(options(tmp_path, tmp_path / "unused", command_runner=LegacyRunner()))
    assert result(events) == git_executor.GIT_INCOMPLETE_TEXT


@async_test
async def test_ssh_executor_five_operations_with_fake_file_transport(tmp_path, caplog) -> None:
    """Exercise all executor operations without claiming real OpenSSH transport acceptance."""
    caplog.set_level("INFO")
    source, remote = make_remote(tmp_path)
    runner = LocalSshRemoteRunner(remote)
    secrets = (SSH_PRIVATE_KEY, SSH_PRIVATE_KEY_BODY, SSH_PROXY_SECRET, SSH_PROXY_URL)

    cloned = await collect(ssh_options(tmp_path, remote, command_runner=runner, limits=limits(idle_seconds=30)))
    assert_success(cloned, "clone")
    repo = tmp_path / "node/workspace/repo"
    assert git(repo, "config", "--get", "remote.origin.url") == SSH_CANONICAL_URL
    binding = json.loads(next((tmp_path / "node/import-results/git-repositories").glob("*.json")).read_text())
    assert binding["origin_url"] == SSH_CANONICAL_URL

    new_head = commit_file(source, "remote.txt", "from SSH remote\n", "SSH remote update")
    git(source, "push", "origin", "main")
    for operation, extra in (
        ("fetch", {}),
        ("ls_remote", {}),
        ("pull", {}),
        ("push", {"branch": "agent-result", "allow_push": True}),
    ):
        events = await collect(
            ssh_options(
                tmp_path,
                remote,
                operation=operation,
                tool_use_id=f"ssh-{operation}",
                command_runner=runner,
                limits=limits(idle_seconds=30),
                **extra,
            )
        )
        assert_success(events, operation)
        assert_recursive_secrets_absent(events, secrets)
    assert git(repo, "rev-parse", "HEAD") == new_head
    assert git(remote, "rev-parse", "refs/heads/agent-result") == new_head

    assert len(runner.preflight_calls) == 5
    for argv, kwargs in runner.preflight_calls:
        assert argv[:5] == ["/usr/bin/ssh-keygen", "-y", "-P", "", "-f"]
        assert len(argv) == 6
        assert "-c" not in argv
        assert kwargs["idle_seconds"] == 20
        assert set(kwargs) == {"env", "idle_seconds"}
        assert kwargs["env"]["GIT_SSH"]
        assert_recursive_secrets_absent(argv, secrets)
        assert_recursive_secrets_absent(kwargs["env"], secrets)
    assert len(runner.calls) > 5
    for argv, env in runner.calls:
        assert "protocol.version=0" in argv
        assert env["GIT_SSH_VARIANT"] == "ssh"
        assert_recursive_secrets_absent(argv, secrets)
        assert_recursive_secrets_absent(env, secrets)
    assert_recursive_secrets_absent(caplog.text, secrets)
    assert "public-key-output-must-be-discarded" not in caplog.text
    for path in (tmp_path / "node").rglob("*"):
        if path.is_file():
            assert_recursive_secrets_absent(path.read_bytes(), secrets)


@async_test
async def test_ssh_canonical_binding_and_clone_replay_accept_equivalent_input_url(tmp_path: Path) -> None:
    _, remote = make_remote(tmp_path)
    first = await collect(ssh_options(tmp_path, remote))
    assert_success(first, "clone")

    class NoCommands:
        async def run(self, argv, **kwargs):
            raise AssertionError("canonical clone replay must not execute Git or ssh-keygen")

    replayed = await collect(ssh_options(tmp_path, remote, command_runner=NoCommands()))
    assert result(replayed) == result(first)

    runner = LocalSshRemoteRunner(remote)
    fetched = await collect(
        ssh_options(
            tmp_path,
            remote,
            operation="fetch",
            url="ssh://git@CODING.EXAMPLE:22/group/repo.git",
            tool_use_id="canonical-fetch",
            command_runner=runner,
        )
    )
    assert_success(fetched, "fetch")

    wrong_runner = LocalSshRemoteRunner(remote)
    wrong = await collect(
        ssh_options(
            tmp_path,
            remote,
            operation="fetch",
            url="ssh://git@coding.example/group/other.git",
            tool_use_id="wrong-ssh-binding",
            command_runner=wrong_runner,
        )
    )
    assert result(wrong) == git_executor.GIT_REPOSITORY_MISMATCH_TEXT
    assert wrong_runner.calls == []
    assert wrong_runner.preflight_calls == []


@async_test
@pytest.mark.parametrize(
    "overrides",
    [
        {"url": REMOTE},
        {"auth": {"type": "basic", "username": "git-user", "secret": SECRET}},
        {"auth": {"type": "ssh_key", "private_key": SSH_PRIVATE_KEY, "secret": SECRET}},
        {"auth": {"type": "ssh_key", "private_key": SSH_PRIVATE_KEY, "known_hosts": "untrusted"}},
        {"auth": {"type": "unknown", "private_key": SSH_PRIVATE_KEY}},
    ],
)
async def test_ssh_scheme_and_exact_auth_union_are_bound_before_any_command(tmp_path, overrides) -> None:
    _, remote = make_remote(tmp_path)
    settings = ssh_options(tmp_path, remote)
    settings.update(overrides)
    events = await collect(settings)
    assert result(events) == git_executor.GIT_INVALID_TEXT
    runner = settings["command_runner"]
    assert runner.calls == []
    assert runner.preflight_calls == []


@async_test
async def test_ssh_denied_push_and_missing_host_key_do_not_open_git_network(tmp_path: Path) -> None:
    _, remote = make_remote(tmp_path)
    await collect(ssh_options(tmp_path, remote))

    denied_runner = LocalSshRemoteRunner(remote)
    denied = await collect(
        ssh_options(
            tmp_path,
            remote,
            operation="push",
            branch="must-not-push",
            allow_push=False,
            tool_use_id="denied-ssh-push",
            command_runner=denied_runner,
        )
    )
    assert result(denied) == git_executor.GIT_DENIED_TEXT
    assert denied_runner.calls == []


@async_test
@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("ssh_authentication_failed", "auth"),
        ("ssh_network_failed", "network"),
    ],
)
async def test_ssh_command_reasons_map_to_fixed_error_text_without_secrets(tmp_path, caplog, reason, expected) -> None:
    caplog.set_level("INFO")
    _, remote = make_remote(tmp_path)

    class FailedRunner(LocalSshRemoteRunner):
        async def run(self, argv, **kwargs):
            if argv[0] != "/usr/bin/ssh-keygen":
                raise GitCommandError(255, reason=reason)
            return await super().run(argv, **kwargs)

    events = await collect(ssh_options(tmp_path, remote, command_runner=FailedRunner(remote)))
    expected_text = {
        "auth": "Git SSH 认证或仓库权限校验失败，请检查私钥和仓库权限",
        "network": git_executor.GIT_NETWORK_FAILED_TEXT,
    }[expected]
    assert result(events) == expected_text
    assert_recursive_secrets_absent(events, (SSH_PRIVATE_KEY, SSH_PRIVATE_KEY_BODY, SSH_PROXY_SECRET))
    assert_recursive_secrets_absent(caplog.text, (SSH_PRIVATE_KEY, SSH_PRIVATE_KEY_BODY, SSH_PROXY_SECRET))


@async_test
@pytest.mark.parametrize("failure", [GitCommandError(255), RuntimeError("private key parser failed")])
async def test_ssh_key_preflight_failure_is_auth_error_and_never_runs_git(tmp_path, caplog, failure) -> None:
    caplog.set_level("INFO")
    _, remote = make_remote(tmp_path)

    class PreflightFailedRunner:
        def __init__(self) -> None:
            self.calls = []

        async def run(self, argv, **kwargs):
            self.calls.append(list(argv))
            assert argv[0] == "/usr/bin/ssh-keygen", "preflight failure must happen before every Git command"
            raise failure

    runner = PreflightFailedRunner()
    events = await collect(ssh_options(tmp_path, remote, command_runner=runner))
    assert result(events) == "Git SSH 认证或仓库权限校验失败，请检查私钥和仓库权限"
    assert len(runner.calls) == 1
    assert "private key parser failed" not in caplog.text
    assert_recursive_secrets_absent(events, (SSH_PRIVATE_KEY, SSH_PRIVATE_KEY_BODY, SSH_PROXY_SECRET))


@async_test
async def test_ssh_key_preflight_timeout_keeps_existing_timeout_semantics(tmp_path: Path) -> None:
    _, remote = make_remote(tmp_path)

    class TimeoutRunner:
        async def run(self, argv, **kwargs):
            assert argv[0] == "/usr/bin/ssh-keygen"
            raise GitCommandTimeoutError

    events = await collect(ssh_options(tmp_path, remote, command_runner=TimeoutRunner()))
    assert result(events) == git_executor.GIT_INCOMPLETE_TEXT


@async_test
@pytest.mark.parametrize(
    "ssh_environment",
    [{"GIT_SSH": "/usr/bin/ssh"}, {"GIT_SSH_COMMAND": "/usr/bin/ssh -o BatchMode=yes"}],
)
@pytest.mark.parametrize(
    ("stderr", "reason"),
    [
        (
            "WORKSPACE_GIT_SSH_PROXY_FAILED\nREMOTE HOST IDENTIFICATION\n"
            "Permission denied (publickey)\nNo route to host",
            "ssh_network_failed",
        ),
        ("WORKSPACE_GIT_SSH_CONFIG_FAILED\npermission denied", "ssh_network_failed"),
        ("Host key verification failed", "command_failed"),
        ("WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED", "command_failed"),
        ("no matching host key type found", "command_failed"),
        ("git@coding.example: Permission denied (publickey).", "ssh_authentication_failed"),
        ("Load key identity: invalid key", "ssh_authentication_failed"),
        ("signing failed for private key", "ssh_authentication_failed"),
        ("Connection reset by peer", "ssh_network_failed"),
        ("ssh_exchange_identification: Connection closed", "ssh_network_failed"),
        ("kex_exchange_identification: Connection closed by remote host", "ssh_network_failed"),
        ("Connection closed by 192.0.2.1 port 22", "ssh_network_failed"),
        ("No route to host", "ssh_network_failed"),
        (
            "REMOTE HOST IDENTIFICATION HAS CHANGED\nPermission denied (publickey)\nNo route to host",
            "ssh_authentication_failed",
        ),
        (
            "no matching host key type found\nPermission denied (publickey)\nNo route to host",
            "ssh_authentication_failed",
        ),
        ("Permission denied (publickey)\nNo route to host", "ssh_authentication_failed"),
    ],
)
async def test_command_classifies_ssh_transport_in_security_order_without_exposing_stderr(
    stderr, reason, ssh_environment
) -> None:
    runner = GitCommandRunner()
    script = f"import sys;sys.stderr.write({(stderr + chr(10) + SECRET)!r});sys.exit(255)"
    with pytest.raises(GitCommandError) as caught:
        await runner.run([sys.executable, "-c", script], env=ssh_environment)
    assert caught.value.reason == reason
    assert str(caught.value) == "git command failed"
    assert SECRET not in str(caught.value)
    assert stderr not in str(caught.value)


@async_test
@pytest.mark.parametrize(
    ("stderr", "legacy_reason"),
    [
        ("WORKSPACE_GIT_SSH_PROXY_FAILED", "network_failed"),
        ("WORKSPACE_GIT_SSH_PROXY_FAILED\nPermission denied", "authentication_failed"),
        ("Host key verification failed", "command_failed"),
        ("WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED", "command_failed"),
        ("no matching host key type found", "command_failed"),
        ("Permission denied (publickey)", "authentication_failed"),
        ("Load key identity: invalid key", "command_failed"),
        ("signing failed for private key", "command_failed"),
        ("Connection reset by peer", "command_failed"),
        ("ssh_exchange_identification: Connection closed", "command_failed"),
        ("kex_exchange_identification: Connection closed by remote host", "command_failed"),
        ("Connection closed by 192.0.2.1 port 22", "command_failed"),
        ("No route to host", "command_failed"),
    ],
)
async def test_ssh_markers_and_network_text_do_not_reclassify_legacy_https_or_hook_errors(
    stderr, legacy_reason
) -> None:
    runner = GitCommandRunner()
    script = f"import sys;sys.stderr.write({stderr!r});sys.exit(128)"
    with pytest.raises(GitCommandError) as caught:
        await runner.run([sys.executable, "-c", script])
    assert caught.value.reason == legacy_reason
    assert str(caught.value) == "git command failed"


@async_test
async def test_ssh_cancellation_drains_runner_before_deleting_auth_temp_directory(tmp_path: Path) -> None:
    _, remote = make_remote(tmp_path)

    class BlockingPreflightRunner:
        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.directory = None
            self.existed_during_drain = False

        async def run(self, argv, **kwargs):
            assert argv[0] == "/usr/bin/ssh-keygen"
            self.directory = Path(argv[-1]).parent
            self.started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.existed_during_drain = self.directory.exists()
                await asyncio.sleep(0.02)
                raise

    runner = BlockingPreflightRunner()
    stream = run_workspace_git(**ssh_options(tmp_path, remote, command_runner=runner))
    assert (await anext(stream))["type"] == "progress"
    pending = asyncio.create_task(anext(stream))
    await asyncio.wait_for(runner.started.wait(), 1)
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert runner.existed_during_drain is True
    assert runner.directory is not None
    assert not runner.directory.exists()
    assert not (tmp_path / "node/workspace/repo").exists()
