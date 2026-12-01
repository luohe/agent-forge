from __future__ import annotations

import asyncio
import base64
import functools
import json
import os
import select
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from core.agent_sdk.node.workspace import git_auth, ssh_proxy
from core.agent_sdk.node.workspace.git_auth import (
    GitAuthError,
    cleanup_expired_ssh_auth,
    temporary_git_auth,
)

SSH_URL = "ssh://git@Coding.Example:22/group/repo.git"
PRIVATE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\r\nYWJjZA==\r\n-----END OPENSSH PRIVATE KEY-----\r\n"
NORMALIZED_PRIVATE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----\nYWJjZA==\n-----END OPENSSH PRIVATE KEY-----\n"
PROXY_URL = "http://proxy.internal:3128"
SSH_PROXY_HELPER = Path(__file__).resolve().parents[5] / "core/agent_sdk/node/workspace/ssh_proxy.py"
PROXY_FAILURE_OUTPUT = b"WORKSPACE_GIT_SSH_PROXY_FAILED\n"


def async_test(function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        asyncio.run(function(*args, **kwargs))

    return wrapper


def enter_ssh_auth(
    tmp_path: Path,
    *,
    auth: dict | None = None,
    url: str | None = SSH_URL,
):
    return temporary_git_auth(
        tmp_path / "application-data-must-not-contain-keys",
        auth or {"type": "ssh_key", "private_key": PRIVATE_KEY},
        PROXY_URL,
        url=url,
    )


@async_test
@pytest.mark.skipif(not Path("/usr/bin/ssh").exists(), reason="OpenSSH is not installed at the fixed path")
async def test_ssh_disables_host_key_verification_and_persistence(tmp_path: Path) -> None:
    application_data = tmp_path / "application-data-must-not-contain-keys"
    async with enter_ssh_auth(tmp_path) as auth:
        temporary_directory = Path(auth.env["GIT_SSH"]).parent
        completed = subprocess.run(
            [auth.env["GIT_SSH"], "-G", "git@coding.example"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        assert "stricthostkeychecking false\n" in completed.stdout
        assert "userknownhostsfile /dev/null\n" in completed.stdout
        assert "globalknownhostsfile /dev/null\n" in completed.stdout
    assert not temporary_directory.exists()
    assert not application_data.exists()


@async_test
@pytest.mark.parametrize(
    "auth",
    [
        {"type": "ssh_key"},
        {"type": "ssh_key", "private_key": PRIVATE_KEY, "username": "git"},
        {"type": "ssh_key", "private_key": PRIVATE_KEY, "known_hosts": "untrusted"},
        {"type": "basic", "private_key": PRIVATE_KEY},
        {"type": "ssh_key", "private_key": 123},
        {"type": "ssh_key", "private_key": PRIVATE_KEY + "\x00"},
    ],
)
async def test_ssh_auth_requires_exact_fields_and_a_bounded_text_private_key(tmp_path: Path, auth: dict) -> None:
    with pytest.raises(GitAuthError) as caught:
        async with enter_ssh_auth(tmp_path, auth=auth):
            pass
    assert str(caught.value) == ""


@async_test
async def test_private_key_over_64_kib_is_rejected_without_leaking_content(tmp_path: Path) -> None:
    private_key = "-----BEGIN OPENSSH PRIVATE KEY-----\n" + "A" * (64 * 1024) + "\n-----END OPENSSH PRIVATE KEY-----\n"
    with pytest.raises(GitAuthError) as caught:
        async with enter_ssh_auth(tmp_path, auth={"type": "ssh_key", "private_key": private_key}):
            pass
    assert private_key not in str(caught.value)


@async_test
async def test_private_key_is_normalized_outside_application_data_and_has_fixed_validation_argv(
    tmp_path: Path,
) -> None:
    application_data = tmp_path / "application-data-must-not-contain-keys"
    async with enter_ssh_auth(tmp_path) as auth:
        assert auth.validate_argv[:5] == ("/usr/bin/ssh-keygen", "-y", "-P", "", "-f")
        key_path = Path(auth.validate_argv[5])
        assert len(auth.validate_argv) == 6
        assert key_path.read_text() == NORMALIZED_PRIVATE_KEY
        assert application_data not in key_path.parents
        assert key_path.stat().st_mode & 0o777 == 0o600
        assert key_path.parent.stat().st_mode & 0o777 == 0o700
    assert not key_path.exists()
    assert not application_data.exists()


@async_test
async def test_ssh_wrapper_permissions_and_secret_free_process_surface(tmp_path: Path) -> None:
    proxy_url = "http://proxy-user:proxy-secret-must-not-leak@proxy.internal:3128"
    async with temporary_git_auth(
        tmp_path / "app-data",
        {"type": "ssh_key", "private_key": PRIVATE_KEY},
        proxy_url,
        url=SSH_URL,
    ) as auth:
        wrapper = Path(auth.env["GIT_SSH"])
        directory = wrapper.parent
        identity = directory / "identity"
        proxy_config = directory / "proxy.json"
        assert auth.env["GIT_SSH_COMMAND"] == str(wrapper)
        assert auth.env["GIT_SSH_VARIANT"] == "ssh"
        assert "SSH_AUTH_SOCK" not in auth.env
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE(wrapper.stat().st_mode) == 0o700
        for path in (identity, proxy_config):
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert json.loads(proxy_config.read_text()) == {"proxy_url": proxy_url}
        script = wrapper.read_text()
        assert script.startswith(f"#!{Path(sys.executable).resolve()}\n")
        assert "/usr/bin/ssh" in script
        assert str(Path(sys.executable).resolve()) in script
        assert "'-F'" in script
        assert "'/dev/null'" in script
        assert "'-T'" in script
        assert "%h" in script
        assert "%p" in script
        assert "SessionType=none" not in script
        assert "SendEnv=-*" in script
        for secret in (NORMALIZED_PRIVATE_KEY, "proxy-secret-must-not-leak", proxy_url):
            assert secret not in script
            assert all(secret not in argument for argument in auth.validate_argv)
            assert all(secret not in value for value in auth.env.values())
        assert str(identity) in script
        assert str(proxy_config) in script
        directory_snapshot = directory
    assert not directory_snapshot.exists()


@async_test
@pytest.mark.skipif(not Path("/usr/bin/ssh").exists(), reason="OpenSSH is not installed at the fixed path")
async def test_wrapper_ssh_g_effective_configuration_ignores_user_config_and_agent(
    tmp_path: Path,
) -> None:
    hostile_home = tmp_path / "hostile-home"
    hostile_home.mkdir()
    (hostile_home / ".ssh").mkdir()
    (hostile_home / ".ssh/config").write_text(
        "Host *\n  StrictHostKeyChecking no\n  UserKnownHostsFile /tmp/untrusted\n"
        "  PreferredAuthentications password\n  ForwardAgent yes\n  SendEnv SECRET\n"
    )
    async with enter_ssh_auth(tmp_path) as auth:
        wrapper = auth.env["GIT_SSH"]
        completed = subprocess.run(
            [wrapper, "-G", "git@coding.example"],
            env={**auth.env, "HOME": str(hostile_home), "SSH_AUTH_SOCK": "/tmp/untrusted-agent"},
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        effective = {}
        for line in completed.stdout.splitlines():
            key, _, value = line.partition(" ")
            effective.setdefault(key, []).append(value)
        expected = {
            "hostname": "coding.example",
            "port": "22",
            "batchmode": "yes",
            "stricthostkeychecking": "no",
            "updatehostkeys": "no",
            "verifyhostkeydns": "no",
            "checkhostip": "no",
            "globalknownhostsfile": "/dev/null",
            "identitiesonly": "yes",
            "identityagent": "none",
            "preferredauthentications": "publickey",
            "passwordauthentication": "no",
            "kbdinteractiveauthentication": "no",
            "numberofpasswordprompts": "0",
            "addkeystoagent": "no",
            "forwardagent": "no",
            "forwardx11": "no",
            "clearallforwardings": "yes",
            "permitlocalcommand": "no",
            "requesttty": "no",
            "controlmaster": "no",
            "controlpersist": "no",
            "connectionattempts": "1",
            "connecttimeout": "20",
            "canonicalizehostname": "no",
            "nohostauthenticationforlocalhost": "no",
            "proxyusefdpass": "no",
            "sessiontype": "default",
            "stdinnull": "no",
        }
        for key, value in expected.items():
            if value == "yes":
                assert effective.get(key) in (["yes"], ["true"]), (key, effective.get(key))
            elif value == "no":
                assert effective.get(key) in (["no"], ["false"]), (key, effective.get(key))
            else:
                assert effective.get(key) == [value], (key, effective.get(key))
        assert effective.get("controlpath") in (None, ["none"])
        directory = Path(wrapper).parent
        assert effective["userknownhostsfile"] == ["/dev/null"]
        assert effective["identityfile"] == [str(directory / "identity")]
        proxy_command = effective["proxycommand"][0]
        assert str(directory / "proxy.json") in proxy_command
        assert "%h" in proxy_command
        assert "%p" in proxy_command
        assert effective.get("sendenv") is None


@async_test
@pytest.mark.parametrize(("target", "expected_returncode"), [("git@coding.example", 0), ("git@other.example", 1)])
@pytest.mark.skipif(not Path("/usr/bin/ssh").exists(), reason="OpenSSH is not installed at the fixed path")
async def test_wrapper_ssh_g_supports_openssh_without_host_field(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str, expected_returncode: int
) -> None:
    # Ubuntu 22's OpenSSH 8.9 omits `host` from ssh -G output. Newer OpenSSH
    # versions may print it, so filter it explicitly to exercise both contracts.
    shim = tmp_path / "ssh-without-host-field"
    shim.write_text(
        f"#!{Path(sys.executable).resolve()}\n"
        "import subprocess\n"
        "import sys\n"
        "arguments = sys.argv[1:]\n"
        "if '-G' not in arguments:\n"
        "    raise SystemExit(2)\n"
        "result = subprocess.run(\n"
        "    ['/usr/bin/ssh', *arguments],\n"
        "    stdin=subprocess.DEVNULL,\n"
        "    stdout=subprocess.PIPE,\n"
        "    stderr=subprocess.PIPE,\n"
        "    check=False,\n"
        ")\n"
        "sys.stdout.buffer.write(b''.join(\n"
        "    line for line in result.stdout.splitlines(keepends=True)\n"
        "    if not line.startswith(b'host ')\n"
        "))\n"
        "sys.stderr.buffer.write(result.stderr)\n"
        "raise SystemExit(result.returncode)\n"
    )
    shim.chmod(0o700)
    monkeypatch.setattr(git_auth, "_SSH_EXECUTABLE", str(shim))

    async with enter_ssh_auth(tmp_path) as auth:
        completed = subprocess.run(
            [auth.env["GIT_SSH"], "-G", target],
            capture_output=True,
            timeout=5,
            check=False,
        )

    if expected_returncode == 0:
        assert completed.returncode == 0, completed.stderr
        assert b"hostname coding.example\n" in completed.stdout
    else:
        assert completed.returncode == 1
        assert completed.stdout == b""
        assert completed.stderr == b"WORKSPACE_GIT_SSH_CONFIG_FAILED\n"


@async_test
@pytest.mark.parametrize(
    ("hostile_setting", "expected_effective"),
    [
        ("HostName redirected.invalid", None),
        ("HostKeyAlias alias.invalid", None),
        ("KnownHostsCommand /tmp/untrusted-known-hosts-command", None),
        ("IdentityFile /tmp/untrusted-identity", None),
        ("CertificateFile /tmp/untrusted-certificate", None),
        ("ProxyUseFdpass yes", "proxyusefdpass no"),
        ("SessionType none", "sessiontype default"),
        ("StdinNull yes", "stdinnull no"),
        ("SendEnv LANG LC_*", None),
    ],
)
@pytest.mark.skipif(not Path("/usr/bin/ssh").exists(), reason="OpenSSH is not installed at the fixed path")
async def test_wrapper_rejects_or_neutralizes_system_wide_transport_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, hostile_setting: str, expected_effective: str | None
) -> None:
    hostile_config = tmp_path / "system-wide-config"
    hostile_config.write_text(f"Host *\n  {hostile_setting}\n")
    shim = tmp_path / "ssh-with-system-config"
    shim.write_text(
        f"#!{Path(sys.executable).resolve()}\n"
        "import os, sys\n"
        "arguments = sys.argv[1:]\n"
        "for index, argument in enumerate(arguments[:-1]):\n"
        "    if argument == '-F' and arguments[index + 1] == '/dev/null':\n"
        f"        arguments[index + 1] = {str(hostile_config)!r}\n"
        "os.execv('/usr/bin/ssh', ['/usr/bin/ssh', *arguments])\n"
    )
    shim.chmod(0o700)
    monkeypatch.setattr(git_auth, "_SSH_EXECUTABLE", str(shim))

    async with enter_ssh_auth(tmp_path) as auth:
        completed = subprocess.run(
            [auth.env["GIT_SSH"], "-G", "git@coding.example"],
            capture_output=True,
            timeout=5,
            check=False,
        )

    if expected_effective is None:
        assert completed.returncode == 1
        assert completed.stdout == b""
        assert completed.stderr == b"WORKSPACE_GIT_SSH_CONFIG_FAILED\n"
        assert b"untrusted" not in completed.stderr
        assert b"redirected" not in completed.stderr
    else:
        assert completed.returncode == 0, completed.stderr
        assert f"{expected_effective}\n".encode() in completed.stdout


@async_test
@pytest.mark.skipif(not Path("/usr/bin/ssh").exists(), reason="OpenSSH is not installed at the fixed path")
async def test_wrapper_neutralizes_localhost_host_authentication_system_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hostile_config = tmp_path / "localhost-system-config"
    hostile_config.write_text("Host localhost\n  NoHostAuthenticationForLocalhost yes\n")
    shim = tmp_path / "ssh-with-localhost-system-config"
    shim.write_text(
        f"#!{Path(sys.executable).resolve()}\n"
        "import os, sys\n"
        "arguments = sys.argv[1:]\n"
        "for index, argument in enumerate(arguments[:-1]):\n"
        "    if argument == '-F' and arguments[index + 1] == '/dev/null':\n"
        f"        arguments[index + 1] = {str(hostile_config)!r}\n"
        "os.execv('/usr/bin/ssh', ['/usr/bin/ssh', *arguments])\n"
    )
    shim.chmod(0o700)
    monkeypatch.setattr(git_auth, "_SSH_EXECUTABLE", str(shim))

    async with enter_ssh_auth(
        tmp_path,
        url="ssh://git@localhost:22/group/repo.git",
    ) as auth:
        completed = subprocess.run(
            [auth.env["GIT_SSH"], "-G", "git@localhost"],
            capture_output=True,
            timeout=5,
            check=False,
        )

    assert completed.returncode == 0, completed.stderr
    assert b"nohostauthenticationforlocalhost no\n" in completed.stdout


@async_test
@pytest.mark.skipif(
    not Path("/usr/bin/ssh").exists() or shutil.which("git") is None,
    reason="OpenSSH and Git are required",
)
async def test_real_git_parses_ssh_command_with_spaces_and_uses_fixed_transport_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temporary_root = tmp_path / "real git root with spaces"
    temporary_root.mkdir()
    monkeypatch.setenv("TMPDIR", str(temporary_root))
    monkeypatch.setattr(git_auth.tempfile, "tempdir", None)
    calls = tmp_path / "fake-ssh-calls.jsonl"
    fake_ssh = tmp_path / "fake-ssh"
    fake_ssh.write_text(
        f"#!{Path(sys.executable).resolve()}\n"
        "import json, os, sys\n"
        "if '-G' in sys.argv:\n"
        "    os.execv('/usr/bin/ssh', ['/usr/bin/ssh', *sys.argv[1:]])\n"
        f"with open({str(calls)!r}, 'a', encoding='utf-8') as handle:\n"
        "    handle.write(json.dumps(sys.argv[1:]) + '\\n')\n"
    )
    fake_ssh.chmod(0o700)
    monkeypatch.setattr(git_auth, "_SSH_EXECUTABLE", str(fake_ssh))
    git = shutil.which("git")
    assert git is not None

    async with enter_ssh_auth(tmp_path) as auth:
        wrapper = auth.env["GIT_SSH"]
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": str(tmp_path),
            "LANG": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
            **auth.env,
        }
        git_with_auth_config = [
            git,
            *(item for config in auth.config for item in ("-c", config)),
        ]
        listed = subprocess.run(
            [*git_with_auth_config, "ls-remote", SSH_URL],
            env=env,
            capture_output=True,
            timeout=10,
            check=False,
        )
        assert calls.exists(), listed.stderr
        assert b"WORKSPACE_GIT_SSH_CONFIG_FAILED" not in listed.stderr

        source = tmp_path / "source"
        source.mkdir()
        subprocess.run([git, "init", "-q", str(source)], check=True, capture_output=True)
        subprocess.run([git, "-C", str(source), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run([git, "-C", str(source), "config", "user.name", "Test"], check=True)
        (source / "file").write_text("content")
        subprocess.run([git, "-C", str(source), "add", "file"], check=True)
        subprocess.run([git, "-C", str(source), "commit", "-q", "-m", "test"], check=True, capture_output=True)
        subprocess.run(
            [*git_with_auth_config, "-C", str(source), "push", SSH_URL, "HEAD:main"],
            env=env,
            capture_output=True,
            timeout=10,
            check=False,
        )

        assert auth.env["GIT_SSH"] == wrapper
        assert auth.env["GIT_SSH_COMMAND"] == shlex.quote(wrapper)

    records = [json.loads(line) for line in calls.read_text().splitlines()]
    assert len(records) == 2
    assert any(argument.startswith("git-upload-pack ") for argument in records[0])
    assert any(argument.startswith("git-receive-pack ") for argument in records[1])
    for arguments in records:
        for option in (
            "NoHostAuthenticationForLocalhost=no",
            "ProxyUseFdpass=no",
            "SessionType=default",
            "StdinNull=no",
            "SendEnv=-*",
        ):
            assert option in arguments


@async_test
@pytest.mark.skipif(not Path("/usr/bin/ssh").exists(), reason="OpenSSH is not installed at the fixed path")
async def test_wrapper_openssh_quotes_spaces_and_escapes_percent_tokens_in_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temporary_root = tmp_path / "root with %h and spaces"
    temporary_root.mkdir()
    monkeypatch.setenv("TMPDIR", str(temporary_root))
    monkeypatch.setattr(git_auth.tempfile, "tempdir", None)
    async with enter_ssh_auth(tmp_path) as auth:
        completed = subprocess.run(
            [auth.env["GIT_SSH"], "-G", "git@coding.example"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        effective = {}
        for line in completed.stdout.splitlines():
            key, _, value = line.partition(" ")
            effective.setdefault(key, []).append(value)
        directory = Path(auth.env["GIT_SSH"]).parent
        assert effective["userknownhostsfile"] == ["/dev/null"]
        assert effective["identityfile"] == [str(directory / "identity").replace("%", "%%")]
        assert "%h" in directory.as_posix()
        assert "%%h" in effective["proxycommand"][0]


@async_test
@pytest.mark.skipif(not Path("/usr/bin/ssh-keygen").exists(), reason="ssh-keygen is unavailable")
async def test_validate_argv_accepts_unencrypted_and_rejects_encrypted_real_private_keys(tmp_path: Path) -> None:
    plain = tmp_path / "plain-key"
    encrypted = tmp_path / "encrypted-key"
    for path, passphrase in ((plain, ""), (encrypted, "test-passphrase")):
        subprocess.run(
            ["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase, "-f", str(path)],
            check=True,
            capture_output=True,
            timeout=5,
        )
    for path, expected_success in ((plain, True), (encrypted, False)):
        private_key = path.read_text()
        async with temporary_git_auth(
            tmp_path / "app-data",
            {"type": "ssh_key", "private_key": private_key},
            PROXY_URL,
            url=SSH_URL,
        ) as auth:
            validated = subprocess.run(auth.validate_argv, capture_output=True, timeout=5)
            assert (validated.returncode == 0) is expected_success
            if expected_success:
                assert validated.stdout.startswith(b"ssh-ed25519 ")
            assert b"test-passphrase" not in validated.stderr


@async_test
async def test_ssh_auth_cleans_files_on_body_exception_and_cancellation(tmp_path: Path) -> None:
    async def fail_inside_context() -> None:
        async with enter_ssh_auth(tmp_path) as auth:
            nonlocal directory
            directory = Path(auth.validate_argv[-1]).parent
            raise RuntimeError("stop")

    directory = tmp_path / "not-created"
    with pytest.raises(RuntimeError, match="stop"):
        await fail_inside_context()
    assert not directory.exists()

    started = asyncio.Event()

    async def wait_inside():
        async with enter_ssh_auth(tmp_path) as auth:
            nonlocal directory
            directory = Path(auth.validate_argv[-1]).parent
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(wait_inside())
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not directory.exists()


def test_expired_ssh_auth_cleanup_only_removes_old_owned_real_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "runtime"
    root.mkdir()
    now = 2_000_000.0
    expired = root / "workspace-git-ssh-expired"
    active = root / "workspace-git-ssh-active"
    boundary = root / "workspace-git-ssh-boundary"
    future = root / "workspace-git-ssh-future"
    unrelated = root / "git-auth-expired"
    for path in (expired, active, boundary, future, unrelated):
        path.mkdir()
        (path / "identity").write_text("test")
    ages = {
        expired: now - 24 * 60 * 60 - 1,
        active: now - 60,
        boundary: now - 24 * 60 * 60,
        future: now + 60,
        unrelated: now - 7 * 24 * 60 * 60,
    }
    for path, modified in ages.items():
        os.utime(path, (modified, modified))
    regular_file = root / "workspace-git-ssh-file"
    regular_file.write_text("do not remove")
    os.utime(regular_file, (0, 0))
    target = root / "symlink-target"
    target.mkdir()
    symlink = root / "workspace-git-ssh-symlink"
    symlink.symlink_to(target, target_is_directory=True)

    cleanup_expired_ssh_auth(root=root, now=now)

    assert not expired.exists()
    for path in (active, boundary, future, unrelated, regular_file, symlink, target):
        assert path.exists() or path.is_symlink(), path

    foreign = root / "workspace-git-ssh-foreign"
    foreign.mkdir()
    os.utime(foreign, (0, 0))
    monkeypatch.setattr(os, "getuid", lambda: foreign.stat().st_uid + 1)
    cleanup_expired_ssh_auth(root=root, now=now)
    assert foreign.exists()


@async_test
async def test_basic_auth_does_not_require_ssh_url(tmp_path: Path) -> None:
    async with temporary_git_auth(
        tmp_path,
        {"type": "basic", "username": "git-user", "secret": "https-secret"},
        PROXY_URL,
    ) as auth:
        assert auth.env["GIT_TERMINAL_PROMPT"] == "0"
        assert "GIT_SSH" not in auth.env


class OneShotProxy:
    def __init__(self, handler) -> None:
        self.handler = handler
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(2)
        self.listener.settimeout(5)
        self.port = self.listener.getsockname()[1]
        self.accept_count = 0
        self.error = None
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.listener.close()
        self.thread.join(6)
        assert not self.thread.is_alive(), "fake proxy did not terminate"
        if exc_type is None and self.error is not None:
            raise self.error

    def _serve(self) -> None:
        connection = None
        try:
            connection, _ = self.listener.accept()
            self.accept_count += 1
            connection.settimeout(5)
            with connection:
                self.handler(connection)
        except OSError as error:
            if self.listener.fileno() != -1:
                self.error = error
        except BaseException as error:
            self.error = error
        finally:
            if connection is not None:
                connection.close()


def receive_proxy_headers(connection: socket.socket) -> bytes:
    request = bytearray()
    while b"\r\n\r\n" not in request:
        chunk = connection.recv(4096)
        if not chunk:
            raise AssertionError("helper closed before sending CONNECT headers")
        request.extend(chunk)
        assert len(request) <= 32 * 1024
    return bytes(request)


def write_proxy_config(path: Path, proxy_url: str) -> None:
    path.write_text(json.dumps({"proxy_url": proxy_url}), encoding="utf-8")


def run_ssh_proxy(
    config: Path,
    *,
    target: str = "target.invalid",
    port: str = "22",
    input_bytes: bytes = b"",
    short_timeout: bool = False,
) -> subprocess.CompletedProcess:
    arguments = [str(config), target, port]
    if short_timeout:
        program = (
            "import runpy,sys;"
            f"namespace=runpy.run_path({str(SSH_PROXY_HELPER)!r});"
            "namespace['_HANDSHAKE_TIMEOUT']=0.05;"
            f"sys.argv=[{str(SSH_PROXY_HELPER)!r},*sys.argv[1:]];"
            "raise SystemExit(namespace['main']())"
        )
        command = [sys.executable, "-I", "-c", program, *arguments]
    else:
        command = [sys.executable, "-I", str(SSH_PROXY_HELPER), *arguments]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        stdout, stderr = process.communicate(input_bytes, timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
        pytest.fail(f"SSH proxy helper timed out: stdout={stdout!r} stderr={stderr!r}")
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


@pytest.mark.parametrize(
    "response",
    [
        b"HTTP/1.0 200 Connection established\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nProxy-Agent: local-test\r\n\r\n",
    ],
)
def test_proxy_http_200_preserves_banner_binary_short_writes_and_half_close(tmp_path: Path, response: bytes) -> None:
    request_headers = []
    received = bytearray()
    payload = bytes(range(256)) * 4096
    banner = b"SSH-2.0-local-test\r\n"
    trailer = b"server-data-after-client-EOF"

    def connected(connection: socket.socket) -> None:
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)
        request_headers.append(receive_proxy_headers(connection))
        connection.sendall(response + banner)
        while True:
            chunk = connection.recv(4096)
            if not chunk:
                break
            received.extend(chunk)
            connection.sendall(chunk)
        connection.sendall(trailer)
        connection.shutdown(socket.SHUT_WR)

    with OneShotProxy(connected) as proxy:
        config = tmp_path / "proxy.json"
        write_proxy_config(config, f"http://localhost:{proxy.port}")
        completed = run_ssh_proxy(config, input_bytes=payload)

    assert completed.returncode == 0
    assert completed.stderr == b""
    assert completed.stdout == banner + payload + trailer
    assert received == payload
    assert len(request_headers) == 1
    assert request_headers[0].startswith(b"CONNECT target.invalid:22 HTTP/1.1\r\n")
    assert b"Host: target.invalid:22\r\n" in request_headers[0]


def test_proxy_remote_eof_closes_stdout_while_stdin_still_relays(tmp_path: Path) -> None:
    received = bytearray()
    banner = b"SSH-2.0-server-half-close\r\n"
    payload = b"client-data-after-server-half-close\x00"

    def half_closed(connection: socket.socket) -> None:
        receive_proxy_headers(connection)
        connection.sendall(b"HTTP/1.1 200 OK\r\n\r\n" + banner)
        connection.shutdown(socket.SHUT_WR)
        while True:
            chunk = connection.recv(4096)
            if not chunk:
                break
            received.extend(chunk)

    process = None
    with OneShotProxy(half_closed) as proxy:
        config = tmp_path / "proxy.json"
        write_proxy_config(config, f"http://localhost:{proxy.port}")
        process = subprocess.Popen(
            [sys.executable, "-I", str(SSH_PROXY_HELPER), str(config), "target.invalid", "22"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            assert process.stdout is not None
            assert process.stdin is not None
            assert select.select([process.stdout], [], [], 2)[0]
            assert process.stdout.read(len(banner)) == banner
            assert select.select([process.stdout], [], [], 2)[0], "stdout EOF was not propagated"
            assert process.stdout.read(1) == b""
            assert process.poll() is None, "helper must keep relaying stdin after remote half-close"
            process.stdin.write(payload)
            process.stdin.close()
            assert process.wait(timeout=5) == 0
            assert process.stderr is not None
            assert process.stderr.read() == b""
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    assert received == payload


def test_proxy_userinfo_is_sent_only_in_connect_authorization(tmp_path: Path) -> None:
    captured = []
    secret = "proxy-password-must-not-leak"

    def connected(connection: socket.socket) -> None:
        captured.append(receive_proxy_headers(connection))
        connection.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
        connection.shutdown(socket.SHUT_WR)

    with OneShotProxy(connected) as proxy:
        config = tmp_path / "proxy.json"
        write_proxy_config(config, f"http://proxy-user:{secret}@localhost:{proxy.port}")
        completed = run_ssh_proxy(config)

    assert completed.returncode == 0
    authorization = base64.b64encode(f"proxy-user:{secret}".encode())
    assert b"Proxy-Authorization: Basic " + authorization + b"\r\n" in captured[0]
    assert secret not in completed.stderr.decode()
    assert secret not in completed.stdout.decode()


def test_proxy_stdout_short_writes_are_forced_and_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    class RemoteEof:
        def recv(self, size: int) -> bytes:
            return b""

        def shutdown(self, how: int) -> None:
            pass

    written = bytearray()
    write_sizes = []
    closed = []

    def short_write(fd: int, data) -> int:
        assert fd == 1
        write_sizes.append(len(data))
        size = min(3, len(data))
        written.extend(data[:size])
        return size

    monkeypatch.setattr(ssh_proxy.os, "read", lambda fd, size: b"")
    monkeypatch.setattr(ssh_proxy.os, "write", short_write)
    monkeypatch.setattr(ssh_proxy.os, "close", lambda fd: closed.append(fd))
    monkeypatch.setattr(ssh_proxy.select, "select", lambda readers, writers, errors: (readers, writers, errors))

    ssh_proxy._forward(RemoteEof(), b"0123456789")

    assert write_sizes == [10, 7, 4, 1]
    assert written == b"0123456789"
    assert closed == [1]


def test_proxy_socket_short_writes_are_forced_and_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    class ShortSendSocket:
        def __init__(self) -> None:
            self.sent = bytearray()
            self.send_sizes = []
            self.shutdowns = []

        def recv(self, size: int) -> bytes:
            return b""

        def send(self, data) -> int:
            self.send_sizes.append(len(data))
            size = min(2, len(data))
            self.sent.extend(data[:size])
            return size

        def shutdown(self, how: int) -> None:
            self.shutdowns.append(how)

    connection = ShortSendSocket()
    reads = iter((b"abcdef", b""))
    monkeypatch.setattr(ssh_proxy.os, "read", lambda fd, size: next(reads))
    monkeypatch.setattr(ssh_proxy.os, "close", lambda fd: None)
    monkeypatch.setattr(ssh_proxy.select, "select", lambda readers, writers, errors: (readers, writers, errors))

    ssh_proxy._forward(connection, b"")

    assert connection.send_sizes == [6, 4, 2]
    assert connection.sent == b"abcdef"
    assert connection.shutdowns == [socket.SHUT_WR]


def test_proxy_main_never_connects_to_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    connections = []
    requests = []
    initial = []

    class ConnectedProxy:
        def __init__(self) -> None:
            self.responses = [b"HTTP/1.1 200 OK\r\n\r\n"]

        def settimeout(self, timeout) -> None:
            pass

        def setblocking(self, blocking) -> None:
            pass

        def sendall(self, data) -> None:
            requests.append(bytes(data))

        def recv(self, size: int) -> bytes:
            return self.responses.pop(0) if self.responses else b""

        def close(self) -> None:
            pass

    def connect_only_to_proxy(address, timeout):
        connections.append(address)
        return ConnectedProxy()

    config = tmp_path / "proxy.json"
    write_proxy_config(config, "http://user:secret@proxy.internal:3128")
    monkeypatch.setattr(ssh_proxy.socket, "create_connection", connect_only_to_proxy)
    monkeypatch.setattr(ssh_proxy.os, "set_blocking", lambda fd, blocking: None)
    monkeypatch.setattr(ssh_proxy, "_forward", lambda connection, data: initial.append(data))
    monkeypatch.setattr(ssh_proxy.sys, "argv", [str(SSH_PROXY_HELPER), str(config), "target.invalid", "22"])

    assert ssh_proxy.main() == 0
    assert connections == [("proxy.internal", 3128)]
    assert all(address[0] != "target.invalid" for address in connections)
    assert requests[0].startswith(b"CONNECT target.invalid:22 HTTP/1.1\r\n")


@pytest.mark.parametrize(
    "response",
    [
        b"HTTP/1.1 407 secret-upstream-response\r\nX-Secret: response-secret\r\n\r\nresponse-body-secret",
        b"HTTP/1.0 403 Forbidden\r\n\r\n",
        b"HTTP/1.1 201 Created\r\n\r\n",
        b"HTTP/1.1 302 Found\r\nLocation: http://elsewhere.invalid/\r\n\r\n",
        b"HTTP/0.9 200 OK\r\n\r\n",
    ],
)
def test_proxy_non_200_or_unsupported_response_has_only_fixed_marker(tmp_path: Path, response: bytes) -> None:
    def rejected(connection: socket.socket) -> None:
        receive_proxy_headers(connection)
        connection.sendall(response)

    with OneShotProxy(rejected) as proxy:
        config = tmp_path / "proxy.json"
        write_proxy_config(config, f"http://user:config-secret@localhost:{proxy.port}")
        completed = run_ssh_proxy(config)

    assert completed.returncode == 1
    assert completed.stdout == b""
    assert completed.stderr == PROXY_FAILURE_OUTPUT
    assert proxy.accept_count == 1
    for secret in (b"secret-upstream-response", b"response-secret", b"response-body-secret", b"config-secret"):
        assert secret not in completed.stderr


def test_proxy_rejects_oversized_response_headers(tmp_path: Path) -> None:
    def oversized(connection: socket.socket) -> None:
        receive_proxy_headers(connection)
        connection.sendall(b"HTTP/1.1 200 OK\r\nX-Padding: " + b"x" * (16 * 1024) + b"\r\n\r\n")

    with OneShotProxy(oversized) as proxy:
        config = tmp_path / "proxy.json"
        write_proxy_config(config, f"http://localhost:{proxy.port}")
        completed = run_ssh_proxy(config)

    assert completed.returncode == 1
    assert completed.stdout == b""
    assert completed.stderr == PROXY_FAILURE_OUTPUT


def test_proxy_handshake_timeout_has_fixed_marker(tmp_path: Path) -> None:
    def stalled(connection: socket.socket) -> None:
        receive_proxy_headers(connection)
        time.sleep(0.3)

    with OneShotProxy(stalled) as proxy:
        config = tmp_path / "proxy.json"
        write_proxy_config(config, f"http://localhost:{proxy.port}")
        completed = run_ssh_proxy(config, short_timeout=True)

    assert completed.returncode == 1
    assert completed.stdout == b""
    assert completed.stderr == PROXY_FAILURE_OUTPUT


@pytest.mark.parametrize(
    "contents",
    [
        b"not-json",
        b"null",
        b"[]",
        b"{}",
        b'{"proxy_url":123}',
        b'{"proxy_url":"http://localhost:3128","extra":true}',
        b'{"url":"http://localhost:3128"}',
        b'{"proxy_url":"https://localhost:3128"}',
        b'{"proxy_url":"http:///missing"}',
        b'{"proxy_url":"http://localhost:abc"}',
        b'{"proxy_url":"http://localhost:99999"}',
        b'{"proxy_url":"http://localhost:3128/path"}',
        b'{"proxy_url":"http://localhost:3128?query=secret"}',
        b'{"proxy_url":"http://localhost:3128#fragment"}',
        b'{"proxy_url":"http://localhost:3128\\nInjected: value"}',
        b'{"proxy_url":"http://user:secret@localhost:3128\\r\\nInjected: value"}',
        b'{"proxy_url":"http://\xe2\x98\x83.example:3128"}',
        b" " * (16 * 1024 + 1) + b'{"proxy_url":"http://localhost:3128"}',
    ],
)
def test_proxy_rejects_bounded_invalid_json_config_without_traceback(tmp_path: Path, contents: bytes) -> None:
    config = tmp_path / "proxy.json"
    config.write_bytes(contents)
    completed = run_ssh_proxy(config)

    assert completed.returncode == 1
    assert completed.stdout == b""
    assert completed.stderr == PROXY_FAILURE_OUTPUT
    assert b"Traceback" not in completed.stderr
    assert b"secret" not in completed.stderr


@pytest.mark.parametrize(
    ("target", "port"),
    [
        ("127.0.0.1", "22"),
        ("2130706433", "22"),
        ("::1", "22"),
        ("target.example.", "22"),
        ("target_example", "22"),
        ("*.example", "22"),
        ("target,other.example", "22"),
        ("target.example", "23"),
        ("target.example", "022"),
        ("target.example", "-1"),
        ("target.example\nInjected", "22"),
        ("bücher.example", "22"),
    ],
)
def test_proxy_validates_dns_target_and_port_22_before_connecting(tmp_path: Path, target: str, port: str) -> None:
    config = tmp_path / "proxy.json"
    write_proxy_config(config, "http://127.0.0.1:1")
    completed = run_ssh_proxy(config, target=target, port=port)

    assert completed.returncode == 1
    assert completed.stdout == b""
    assert completed.stderr == PROXY_FAILURE_OUTPUT
    assert target.encode("utf-8", "ignore") not in completed.stderr


def test_proxy_rejects_invalid_cli_arity_without_usage_or_traceback(tmp_path: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-I", str(SSH_PROXY_HELPER)], capture_output=True, timeout=5, check=False
    )
    assert completed.returncode == 1
    assert completed.stdout == b""
    assert completed.stderr == PROXY_FAILURE_OUTPUT
