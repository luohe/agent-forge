"""Workspace Git-over-SSH v1 protocol and Node URL validation contracts."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from core.agent_sdk.node.workspace.git_executor import (
    GIT_INVALID_TEXT,
    GIT_SSH_AUTH_FAILED_TEXT,
    run_workspace_git,
)
from core.agent_sdk.node.workspace.git_repository import GitValidationError
from core.agent_sdk.node.workspace.url_import import ImportLimits
from core.tools.entities.tool_entities import ToolInvokeMessage
from services.workspace_import_instruction import IMPORT_INVALID_TEXT, URL_REJECTED_TEXT, workspace_download_instruction

_PRIVATE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\r\nYWJjZA==\r\n-----END OPENSSH PRIVATE KEY-----\r\n"
_NORMALIZED_PRIVATE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nYWJjZA==\n-----END OPENSSH PRIVATE KEY-----\n"
_SSH_URL = "ssh://git@Coding.Example:22/group/repo.git"
_NORMALIZED_SSH_URL = "ssh://git@coding.example/group/repo.git"


def _assert_secret_absent(value, secret: str) -> None:
    if not secret:
        return
    if isinstance(value, str):
        assert secret not in value, "secret found in decoded string"
    elif isinstance(value, dict):
        for key, item in value.items():
            _assert_secret_absent(key, secret)
            _assert_secret_absent(item, secret)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _assert_secret_absent(item, secret)


def _json_message(payload: dict) -> ToolInvokeMessage:
    return ToolInvokeMessage(
        type=ToolInvokeMessage.MessageType.JSON,
        message=ToolInvokeMessage.JsonMessage(json_object=payload),
    )


def _git_instruction(operation: str = "clone", **overrides):
    git = {
        "operation": operation,
        "path": "repo",
        "url": _SSH_URL,
        "allow_push": operation == "push",
        "auth": {"type": "ssh_key", "private_key": _PRIVATE_KEY},
    }
    if operation == "push":
        git["branch"] = "main"
    git.update(overrides)
    return workspace_download_instruction(
        [_json_message({"workspace_import": {"version": 1, "git": git}})],
        tool_use_id="toolu_ssh_01",
        app_id="app-1",
        runtime_role="preview",
        tenant_id="tenant-1",
    )


@pytest.mark.parametrize("operation", ["clone", "fetch", "pull", "ls_remote", "push"])
def test_ssh_git_operations_normalize_url_and_private_key(operation: str) -> None:
    result = _git_instruction(operation)

    instruction = result["workspace_git"]
    assert instruction["operation"] == operation
    assert instruction["url"] == _NORMALIZED_SSH_URL
    assert instruction["auth"] == {"type": "ssh_key", "private_key": _NORMALIZED_PRIVATE_KEY}
    assert instruction["branch"] == ("main" if operation == "push" else None)


@pytest.mark.parametrize(
    "url",
    [
        "ssh://coding.example/group/repo.git",
        "ssh://@coding.example/group/repo.git",
        "ssh://:secret@coding.example/group/repo.git",
        "ssh://git:secret@coding.example/group/repo.git",
        "ssh://-git@coding.example/group/repo.git",
        "ssh://.git@coding.example/group/repo.git",
        "ssh://git%40admin@coding.example/group/repo.git",
        "ssh://git@admin@coding.example/group/repo.git",
        "ssh://git user@coding.example/group/repo.git",
        "ssh://git@/group/repo.git",
        "ssh://git@coding.example./group/repo.git",
        "ssh://git@127.0.0.1/group/repo.git",
        "ssh://git@2130706433/group/repo.git",
        "ssh://git@0x7f000001/group/repo.git",
        "ssh://git@[::1]/group/repo.git",
        "ssh://git@coding_example/group/repo.git",
        "ssh://git@-coding.example/group/repo.git",
        "ssh://git@coding-.example/group/repo.git",
        "ssh://git@coding..example/group/repo.git",
        "ssh://git@bücher.example/group/repo.git",
        "ssh://git@K.example/group/repo.git",
        "ssh://git@kK.example/group/repo.git",
        "ssh://git@coding.example:23/group/repo.git",
        "ssh://git@coding.example:022/group/repo.git",
        "ssh://git@coding.example:/group/repo.git",
        "ssh://git@coding.example:abc/group/repo.git",
        "ssh://git@coding.example",
        "ssh://git@coding.example/",
        "ssh://git@coding.example//repo.git",
        "ssh://git@coding.example/group//repo.git",
        "ssh://git@coding.example/./repo.git",
        "ssh://git@coding.example/../repo.git",
        "ssh://git@coding.example/group/./repo.git",
        "ssh://git@coding.example/group/../repo.git",
        "ssh://git@coding.example/-group/repo.git",
        "ssh://git@coding.example/group/repo.git?x=1",
        "ssh://git@coding.example/group/repo.git?",
        "ssh://git@coding.example/group/repo.git#fragment",
        "ssh://git@coding.example/group/repo.git#",
        "ssh://git@coding.example/group/repo%2egit",
        "ssh://git@coding.example/group/repo git",
        "ssh://git@coding.example/group/repo\\git",
        "ssh://git@coding.example/group/repo\ngit",
        "ssh://git@coding.example/group/repo\x7fgit",
        "git@coding.example:group/repo.git",
    ],
)
def test_ssh_git_rejects_unsafe_urls_without_leaking_secrets(url: str) -> None:
    result = _git_instruction(url=url)

    assert result == {"content": [{"type": "text", "text": URL_REJECTED_TEXT}], "is_error": True}
    _assert_secret_absent(result, _PRIVATE_KEY)
    _assert_secret_absent(result, _NORMALIZED_PRIVATE_KEY)
    _assert_secret_absent(result, url)


@pytest.mark.parametrize(
    "url",
    [
        "ssh://git@" + "a" * 64 + ".example/group/repo.git",
        "ssh://git@" + ".".join(["a" * 63] * 4) + "/group/repo.git",
        "ssh://" + "u" * 65 + "@coding.example/group/repo.git",
        "ssh://git@coding.example/" + "a" * 256,
    ],
)
def test_ssh_git_enforces_url_length_limits(url: str) -> None:
    result = _git_instruction(url=url)
    assert result["is_error"] is True
    assert result["content"][0]["text"] == URL_REJECTED_TEXT


@pytest.mark.parametrize(
    "key_type", ["OPENSSH PRIVATE KEY", "RSA PRIVATE KEY", "EC PRIVATE KEY", "DSA PRIVATE KEY", "PRIVATE KEY"]
)
def test_ssh_git_accepts_unencrypted_openssh_readable_pem_types(key_type: str) -> None:
    private_key = f"-----BEGIN {key_type}-----\rYWJjZA==\r-----END {key_type}-----\r"
    result = _git_instruction(auth={"type": "ssh_key", "private_key": private_key})

    assert result["workspace_git"]["auth"]["private_key"] == (
        f"-----BEGIN {key_type}-----\nYWJjZA==\n-----END {key_type}-----\n"
    )


@pytest.mark.parametrize(
    "private_key",
    [
        "",
        "not-a-private-key",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nYWJjZA==\n-----END OPENSSH PRIVATE KEY-----",
        "-----BEGIN OPENSSH PRIVATE KEY-----\n-----END OPENSSH PRIVATE KEY-----\n",
        "-----BEGIN OPENSSH PRIVATE KEY-----\n\n-----END OPENSSH PRIVATE KEY-----\n",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nYWJjZA==\n-----END RSA PRIVATE KEY-----\n",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nYWJjZA==\n-----END OPENSSH PRIVATE KEY-----\ngarbage",
        "prefix\n-----BEGIN OPENSSH PRIVATE KEY-----\nYWJjZA==\n-----END OPENSSH PRIVATE KEY-----\n",
        "-----BEGIN OPENSSH PRIVATE KEY-----\n****\n-----END OPENSSH PRIVATE KEY-----\n",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nYW JjZA==\n-----END OPENSSH PRIVATE KEY-----\n",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nYQ\n-----END OPENSSH PRIVATE KEY-----\n",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nZh==\n-----END OPENSSH PRIVATE KEY-----\n",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nYWJjZA===\n-----END OPENSSH PRIVATE KEY-----\n",
        "-----BEGIN ENCRYPTED PRIVATE KEY-----\nYWJjZA==\n-----END ENCRYPTED PRIVATE KEY-----\n",
        (
            "-----BEGIN RSA PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\n"
            "DEK-Info: AES-128-CBC,0123456789ABCDEF\n\nYWJjZA==\n-----END RSA PRIVATE KEY-----\n"
        ),
        "-----BEGIN CERTIFICATE-----\nYWJjZA==\n-----END CERTIFICATE-----\n",
    ],
)
def test_ssh_git_rejects_invalid_or_encrypted_pem_without_leaking_key(private_key: str) -> None:
    result = _git_instruction(auth={"type": "ssh_key", "private_key": private_key})

    assert result == {"content": [{"type": "text", "text": IMPORT_INVALID_TEXT}], "is_error": True}
    if private_key:
        _assert_secret_absent(result, private_key)


def test_ssh_git_rejects_private_key_over_64_kib_without_leaking_key() -> None:
    private_key = "-----BEGIN OPENSSH PRIVATE KEY-----\n" + "A" * (64 * 1024) + "\n-----END OPENSSH PRIVATE KEY-----\n"
    result = _git_instruction(auth={"type": "ssh_key", "private_key": private_key})

    assert result == {"content": [{"type": "text", "text": IMPORT_INVALID_TEXT}], "is_error": True}
    _assert_secret_absent(result, private_key)


@pytest.mark.parametrize(
    ("url", "auth"),
    [
        (
            _NORMALIZED_SSH_URL,
            {"type": "basic", "username": "internal", "secret": "basic-secret-must-not-leak"},
        ),
        (
            "https://Coding.Example/group/repo.git",
            {"type": "ssh_key", "private_key": _PRIVATE_KEY},
        ),
        (
            _NORMALIZED_SSH_URL,
            {"type": "ssh_key", "private_key": _PRIVATE_KEY, "username": "git"},
        ),
        (
            _NORMALIZED_SSH_URL,
            {"type": "ssh_key", "private_key": _PRIVATE_KEY, "secret": "unexpected"},
        ),
        (
            _NORMALIZED_SSH_URL,
            {"type": "ssh_key", "private_key": _PRIVATE_KEY, "known_hosts": "unexpected"},
        ),
        (
            _NORMALIZED_SSH_URL,
            {"type": "ssh_key", "private_key": _PRIVATE_KEY, "proxy": "unexpected"},
        ),
        (
            _NORMALIZED_SSH_URL,
            {"type": "ssh_key", "private_key": _PRIVATE_KEY, "unknown": True},
        ),
        (_NORMALIZED_SSH_URL, {"type": "bearer", "private_key": _PRIVATE_KEY}),
        (_NORMALIZED_SSH_URL, {"type": "ssh_key", "private_key": 123}),
    ],
)
def test_git_scheme_and_auth_must_match_exactly(url: str, auth: dict) -> None:
    result = _git_instruction(url=url, auth=auth)

    assert result == {"content": [{"type": "text", "text": IMPORT_INVALID_TEXT}], "is_error": True}
    _assert_secret_absent(result, _PRIVATE_KEY)
    _assert_secret_absent(result, _NORMALIZED_PRIVATE_KEY)
    _assert_secret_absent(result, "basic-secret-must-not-leak")


def test_ssh_git_rejects_unknown_git_field() -> None:
    result = _git_instruction(unknown=True)
    assert result == {"content": [{"type": "text", "text": IMPORT_INVALID_TEXT}], "is_error": True}


def test_ssh_git_acceptance_and_rejection_logs_omit_private_key(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("INFO", logger="services.workspace_import_instruction"):
        _git_instruction()
        _git_instruction(auth={"type": "ssh_key", "private_key": _PRIVATE_KEY, "unknown": True})

    assert len(caplog.records) == 2
    rendered = "\n".join(record.getMessage() for record in caplog.records)
    assert "result=accepted" in rendered
    assert "result=rejected" in rendered
    _assert_secret_absent(rendered, _PRIVATE_KEY)
    _assert_secret_absent(rendered, _NORMALIZED_PRIVATE_KEY)


def _node_ssh_url(url) -> str:
    from core.agent_sdk.node.workspace.git_repository import validate_ssh_repository_url

    return validate_ssh_repository_url(url)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (_SSH_URL, _NORMALIZED_SSH_URL),
        ("ssh://user_name@localhost/group_1/repo-name.git", "ssh://user_name@localhost/group_1/repo-name.git"),
        ("ssh://git@coding.example/" + "a" * 255, "ssh://git@coding.example/" + "a" * 255),
    ],
)
def test_node_ssh_url_helper_normalizes_valid_urls(url: str, expected: str) -> None:
    assert _node_ssh_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "ssh://coding.example/group/repo.git",
        "ssh://@coding.example/group/repo.git",
        "ssh://:secret@coding.example/group/repo.git",
        "ssh://git:secret@coding.example/group/repo.git",
        "ssh://-git@coding.example/group/repo.git",
        "ssh://.git@coding.example/group/repo.git",
        "ssh://git%40admin@coding.example/group/repo.git",
        "ssh://git@admin@coding.example/group/repo.git",
        "ssh://git user@coding.example/group/repo.git",
        "ssh://git@/group/repo.git",
        "ssh://git@coding.example./group/repo.git",
        "ssh://git@127.0.0.1/group/repo.git",
        "ssh://git@2130706433/group/repo.git",
        "ssh://git@0x7f000001/group/repo.git",
        "ssh://git@[::1]/group/repo.git",
        "ssh://git@coding_example/group/repo.git",
        "ssh://git@-coding.example/group/repo.git",
        "ssh://git@coding-.example/group/repo.git",
        "ssh://git@coding..example/group/repo.git",
        "ssh://git@bücher.example/group/repo.git",
        "ssh://git@K.example/group/repo.git",
        "ssh://git@kK.example/group/repo.git",
        "ssh://git@coding.example:23/group/repo.git",
        "ssh://git@coding.example:022/group/repo.git",
        "ssh://git@coding.example:/group/repo.git",
        "ssh://git@coding.example:abc/group/repo.git",
        "ssh://git@coding.example",
        "ssh://git@coding.example/",
        "ssh://git@coding.example//repo.git",
        "ssh://git@coding.example/group//repo.git",
        "ssh://git@coding.example/./repo.git",
        "ssh://git@coding.example/../repo.git",
        "ssh://git@coding.example/group/./repo.git",
        "ssh://git@coding.example/group/../repo.git",
        "ssh://git@coding.example/-group/repo.git",
        "ssh://git@coding.example/group/repo.git?x=1",
        "ssh://git@coding.example/group/repo.git?",
        "ssh://git@coding.example/group/repo.git#fragment",
        "ssh://git@coding.example/group/repo.git#",
        "ssh://git@coding.example/group/repo%2egit",
        "ssh://git@coding.example/group/repo git",
        "ssh://git@coding.example/group/repo\\git",
        "ssh://git@coding.example/group/repo\ngit",
        "ssh://git@coding.example/group/repo\x7fgit",
        "git@coding.example:group/repo.git",
        "ssh://git@" + "a" * 64 + ".example/group/repo.git",
        "ssh://git@" + ".".join(["a" * 63] * 4) + "/group/repo.git",
        "ssh://" + "u" * 65 + "@coding.example/group/repo.git",
        "ssh://git@coding.example/" + "a" * 256,
    ],
)
def test_node_ssh_url_helper_uses_the_same_rejection_rules(url) -> None:
    with pytest.raises(GitValidationError):
        _node_ssh_url(url)


@pytest.mark.parametrize(
    ("auth", "expected", "expected_prevalidation_calls"),
    [
        ({"type": "ssh_key", "private_key": _NORMALIZED_PRIVATE_KEY}, GIT_SSH_AUTH_FAILED_TEXT, 1),
        ({"type": "basic", "username": "git", "secret": "basic-secret-must-not-leak"}, GIT_INVALID_TEXT, 0),
    ],
)
def test_node_executor_auth_binding_and_ssh_key_do_not_require_host_key_config(
    auth, expected, expected_prevalidation_calls, tmp_path: Path
) -> None:
    class NoCommandRunner:
        def __init__(self) -> None:
            self.calls = []

        async def run(self, argv, **kwargs):
            self.calls.append(argv)
            raise AssertionError("stop after the SSH private-key preflight")

    async def collect():
        return [
            event
            async for event in run_workspace_git(
                data_path=tmp_path / "node",
                operation="clone",
                path="repo",
                url=_NORMALIZED_SSH_URL,
                allow_push=False,
                auth=auth,
                credential_ref_id="credential-1",
                tool_use_id="toolu_ssh_node",
                proxy_url="http://proxy.internal:3128",
                limits=ImportLimits(
                    max_archive_bytes=1024,
                    max_extracted_bytes=1024,
                    max_files=100,
                    idle_seconds=1,
                    disk_min_free_bytes=0,
                ),
                command_runner=runner,
            )
        ]

    (tmp_path / "node/workspace").mkdir(parents=True)
    runner = NoCommandRunner()
    events = asyncio.run(collect())

    assert events[-1]["is_error"] is True
    assert events[-1]["content"][0]["text"] == expected
    assert len(runner.calls) == expected_prevalidation_calls
    if expected_prevalidation_calls:
        assert runner.calls[0][0] == "/usr/bin/ssh-keygen"
    assert not (tmp_path / "node/workspace/repo").exists()
    _assert_secret_absent(events, _NORMALIZED_PRIVATE_KEY)
    _assert_secret_absent(events, "basic-secret-must-not-leak")


def test_secret_guard_detects_complete_private_key_in_progress_frame() -> None:
    events = [
        {"type": "progress", "bytes_written": 0, "bytes_total": None},
        {"type": "progress", "bytes_written": 1, "injected": _NORMALIZED_PRIVATE_KEY},
    ]
    with pytest.raises(AssertionError):
        _assert_secret_absent(events, _NORMALIZED_PRIVATE_KEY)
