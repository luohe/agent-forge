"""App container runtime probe (Probe #1).

Task 0 freezes two guarantees the downstream App-runtime tasks depend on:

1. The App image builds from ``api/Dockerfile``.
2. Inside that image a full Claude Agent SDK session writes only under the two
   persisted directories ``/app-data/workspace`` (the session ``cwd``) and
   ``/app-data/claude`` (``CLAUDE_CONFIG_DIR``) -- i.e. ``claude/`` is the only
   config write point, so the persisted mount can be scoped to those two paths.

The module has two roles that share one file:

* Host role -- :class:`AppRuntimeProbe` (used by the pytest fixture) runs the
  built ``agentforge-app-probe`` image with ``docker run``, bind-mounting this
  ``fixtures/`` directory read-only into the container and invoking this same
  file there as the in-container driver, then parses the JSON result it prints.
  The driver is mounted rather than baked in because the App image excludes
  ``api/tests`` (correct production hygiene -- test drivers do not ship to prod).
* Container role -- ``python probe_workspace.py --in-container`` drives one
  Claude session (connect -> tool call -> ResultMessage -> interrupt ->
  disconnect -> resume) under a fresh ``/app-data`` tmpfs, captures every path
  written outside the persisted directories, and emits the result as JSON.

The probe never fabricates a pass: if the in-container session cannot reach a
model (no credentials / no network egress from the container), the driver exits
non-zero and the host role raises, surfacing the real blocker.
"""

from __future__ import annotations

import asyncio
import importlib.metadata
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_DEFAULT_IMAGE = "agentforge-app-probe"
_IMAGE_ENV = "AGENTFORGE_APP_PROBE_IMAGE"
_CONTAINER_FLAG = "--in-container"
_RESULT_PREFIX = "APP_RUNTIME_PROBE_RESULT "
# The App image excludes api/tests, so the driver is bind-mounted here at runtime.
_CONTAINER_FIXTURES_DIR = "/opt/app-runtime-probe"
_CONTAINER_DRIVER_PATH = f"{_CONTAINER_FIXTURES_DIR}/probe_workspace.py"

_APP_DATA = Path("/app-data")
_WORKSPACE = _APP_DATA / "workspace"
_CLAUDE_CONFIG = _APP_DATA / "claude"
_PERSISTED_DIRS = (_WORKSPACE, _CLAUDE_CONFIG)
# Writable locations a stray write could land in. Non-existent roots are skipped.
_WATCHED_ROOTS = (_APP_DATA, Path("/home/dify"), Path("/tmp"), Path("/var/tmp"), Path("/app/api"))
_EXPECTED_TOOLS = ("Bash", "Edit", "Glob", "Grep", "Read", "Write")
# Anthropic environment forwarded into the container so the session can reach a model.
# Values come from the host environment only -- never hard-coded -- so no endpoint or
# credential is baked into this file. Set these before running the probe:
#   ANTHROPIC_BASE_URL   the model endpoint the container can reach
#   ANTHROPIC_AUTH_TOKEN bearer credential (SDK sends it as `Authorization: Bearer`)
#   APP_RUNTIME_PROBE_MODEL   model id passed to ClaudeAgentOptions.model
_ANTHROPIC_ENV_KEYS = (
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_MODEL",
    "ANTHROPIC_DEFAULT_SONNET_MODEL",
    "ANTHROPIC_DEFAULT_OPUS_MODEL",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL",
)
_MODEL_ENV = "APP_RUNTIME_PROBE_MODEL"
# Optional extra /etc/hosts entries for the container, so an internal endpoint hostname
# resolves. Format matches `docker run --add-host`: "host:ip[,host:ip...]".
_ADD_HOSTS_ENV = "APP_RUNTIME_PROBE_ADD_HOSTS"
# Optional docker entrypoint override; the App image's default entrypoint starts gunicorn
# and would swallow the probe command, so default to running python directly.
_ENTRYPOINT_ENV = "APP_RUNTIME_PROBE_ENTRYPOINT"
_DEFAULT_ENTRYPOINT = "python3"


@dataclass(frozen=True)
class AppRuntimeProbeResult:
    """Frozen container-contract result consumed by the Task 0 assertions."""

    sdk_version: str
    runtime_version: str
    writes_outside_persisted_dirs: bool
    visible_tools: set[str]
    resumed: bool
    stopped_cleanly: bool
    no_orphan_procs: bool


# --------------------------------------------------------------------------- #
# Host role: orchestrate the probe inside the built image.
# --------------------------------------------------------------------------- #
class AppRuntimeProbe:
    """Runs the in-container probe against the built App image and parses it."""

    def __init__(self, image: str | None = None, *, timeout: float = 300.0) -> None:
        self._image = image or os.environ.get(_IMAGE_ENV, _DEFAULT_IMAGE)
        self._timeout = timeout

    async def run(self) -> AppRuntimeProbeResult:
        return await asyncio.to_thread(self._run_blocking)

    def _run_blocking(self) -> AppRuntimeProbeResult:
        try:
            completed = subprocess.run(
                self._docker_argv(),
                capture_output=True,
                text=True,
                timeout=self._timeout,
            )
        except subprocess.TimeoutExpired as error:
            raise AssertionError(
                f"app runtime probe timed out after {self._timeout}s inside {self._image!r}; "
                "the in-container Claude session never returned a result"
            ) from error
        payload = self._extract_payload(completed)
        return AppRuntimeProbeResult(
            sdk_version=payload["sdk_version"],
            runtime_version=payload["runtime_version"],
            writes_outside_persisted_dirs=payload["writes_outside_persisted_dirs"],
            visible_tools=set(payload["visible_tools"]),
            resumed=payload["resumed"],
            stopped_cleanly=payload["stopped_cleanly"],
            no_orphan_procs=payload["no_orphan_procs"],
        )

    def _docker_argv(self) -> list[str]:
        fixtures_dir = Path(__file__).resolve().parent
        entrypoint = os.environ.get(_ENTRYPOINT_ENV, _DEFAULT_ENTRYPOINT)
        argv = [
            "docker",
            "run",
            "--rm",
            "--add-host",
            "host.docker.internal:host-gateway",
        ]
        for host_entry in self._extra_add_hosts():
            argv += ["--add-host", host_entry]
        argv += [
            "--tmpfs",
            f"{_APP_DATA}:mode=1777",
            "-v",
            f"{fixtures_dir}:{_CONTAINER_FIXTURES_DIR}:ro",
            "-e",
            f"CLAUDE_CONFIG_DIR={_CLAUDE_CONFIG}",
        ]
        argv += self._forwarded_anthropic_env()
        # Override the image entrypoint: the App image starts gunicorn by default,
        # which would swallow the probe command and hang with no output.
        argv += ["--entrypoint", entrypoint]
        argv += [self._image, _CONTAINER_DRIVER_PATH, _CONTAINER_FLAG]
        return argv

    @staticmethod
    def _extra_add_hosts() -> list[str]:
        raw = os.environ.get(_ADD_HOSTS_ENV, "")
        return [entry.strip() for entry in raw.split(",") if entry.strip()]

    def _forwarded_anthropic_env(self) -> list[str]:
        forwarded: list[str] = []
        for key in _ANTHROPIC_ENV_KEYS:
            value = os.environ.get(key)
            if not value:
                continue
            if key == "ANTHROPIC_BASE_URL":
                value = _rewrite_loopback_for_container(value)
            forwarded += ["-e", f"{key}={value}"]
        model = os.environ.get(_MODEL_ENV)
        if model:
            forwarded += ["-e", f"{_MODEL_ENV}={model}"]
        return forwarded

    def _extract_payload(self, completed: subprocess.CompletedProcess[str]) -> dict[str, Any]:
        for line in reversed(completed.stdout.splitlines()):
            if line.startswith(_RESULT_PREFIX):
                return json.loads(line[len(_RESULT_PREFIX) :])
        raise AssertionError(
            "app runtime probe produced no result line "
            f"(exit={completed.returncode}, image={self._image!r}).\n"
            f"--- stdout ---\n{completed.stdout}\n--- stderr ---\n{completed.stderr}"
        )


def _rewrite_loopback_for_container(url: str) -> str:
    """A host loopback endpoint is unreachable from the container network."""

    for loopback in ("127.0.0.1", "localhost", "0.0.0.0"):
        if loopback in url:
            return url.replace(loopback, "host.docker.internal")
    return url


# --------------------------------------------------------------------------- #
# Container role: drive one full session and report the write set.
# --------------------------------------------------------------------------- #
async def _run_in_container() -> dict[str, Any]:
    # The probe's own interpreter must not pollute the measured write set: importing
    # claude_agent_sdk and its deps (anyio, opentelemetry, importlib_metadata, ...)
    # would otherwise drop reproducible ``__pycache__/*.pyc`` caches under the venv.
    # Those are interpreter artifacts, not Claude session state, so suppress them here
    # for this process (the Claude CLI is a node binary and writes no bytecode).
    sys.dont_write_bytecode = True

    import claude_agent_sdk
    from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from recording_session_store import RecordingSessionStore

    for directory in _PERSISTED_DIRS:
        directory.mkdir(parents=True, exist_ok=True)

    bundled_cli = Path(claude_agent_sdk.__file__).parent / "_bundled/claude"
    # One store spans both the initial session and the resume so resume reads back
    # exactly what the first session persisted (mirrors the SDK contract probe).
    store = RecordingSessionStore()

    # The CLI subprocess reads its model endpoint and credentials from the environment;
    # forward whatever the host injected (base_url + bearer token) on top of the config dir.
    session_env = {"CLAUDE_CONFIG_DIR": str(_CLAUDE_CONFIG)}
    for key in ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"):
        value = os.environ.get(key)
        if value:
            session_env[key] = value
    model = os.environ.get(_MODEL_ENV) or None

    def options(*, resume: str | None) -> ClaudeAgentOptions:
        return ClaudeAgentOptions(
            cwd=_WORKSPACE,
            cli_path=bundled_cli,
            env=dict(session_env),
            model=model,
            tools=list(_EXPECTED_TOOLS),
            allowed_tools=list(_EXPECTED_TOOLS),
            permission_mode="dontAsk",
            setting_sources=[],
            session_store=store,
            session_store_flush="eager",
            resume=resume,
        )

    baseline = _write_baseline()
    session_started_at = time.time()

    observations = _Observations()
    write_prompt = "Use the Write tool to create probe_artifact.txt containing the word ready, then reply done."
    stream = _MessageStream(write_prompt)
    client = ClaudeSDKClient(options=options(resume=None))
    await client.connect(stream)
    transport = client._transport
    process = transport._process
    reader = asyncio.create_task(_read_messages(client, observations))
    try:
        await asyncio.wait_for(observations.initialized.wait(), timeout=90)
        await asyncio.wait_for(observations.tool_result_received.wait(), timeout=120)
        await stream.send("Write a very long numbered list without using any tools.")
        await asyncio.sleep(0.2)
        await client.interrupt()
        await asyncio.wait_for(observations.interrupted_result_received.wait(), timeout=90)
    finally:
        await stream.close()
        await client.disconnect()
        await asyncio.wait_for(reader, timeout=15)

    if observations.session_id is None:
        raise RuntimeError("SDK never emitted a session_id; session did not initialise")

    resumed = await _resume(store, options, observations.session_id, ClaudeSDKClient)

    outside_writes = _writes_outside_persisted_dirs(baseline, session_started_at)
    no_orphans = process.returncode is not None and not _lingering_runtime_processes()

    return {
        "sdk_version": importlib.metadata.version("claude-agent-sdk"),
        "runtime_version": observations.runtime_version,
        "writes_outside_persisted_dirs": bool(outside_writes),
        "outside_write_paths": sorted(outside_writes),
        "visible_tools": sorted(observations.visible_tools),
        "resumed": resumed,
        "stopped_cleanly": observations.interrupted_result_received.is_set(),
        "no_orphan_procs": no_orphans,
    }


async def _resume(store, options_factory, session_id, client_type) -> bool:
    stream = _MessageStream("Reply with the single word resumed.")
    await stream.close()
    loads_before = len(store.loads)
    client = client_type(options=options_factory(resume=session_id))
    observations = _Observations()
    await client.connect(stream)
    try:
        await asyncio.wait_for(_read_messages(client, observations), timeout=90)
    finally:
        await client.disconnect()
    resume_hit = any(load.hit for load in store.loads[loads_before:])
    return resume_hit and observations.session_id == session_id


class _MessageStream:
    def __init__(self, initial_prompt: str) -> None:
        self._queue: asyncio.Queue[dict[str, Any] | object] = asyncio.Queue()
        self._end = object()
        self._queue.put_nowait(_user_message(initial_prompt))

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        while (message := await self._queue.get()) is not self._end:
            yield message

    async def send(self, prompt: str) -> None:
        await self._queue.put(_user_message(prompt))

    async def close(self) -> None:
        await self._queue.put(self._end)


class _Observations:
    def __init__(self) -> None:
        self.initialized = asyncio.Event()
        self.tool_result_received = asyncio.Event()
        self.interrupted_result_received = asyncio.Event()
        self.runtime_version = ""
        self.session_id: str | None = None
        self.visible_tools: set[str] = set()


async def _read_messages(client, observations: _Observations) -> None:
    from claude_agent_sdk import ResultMessage, SystemMessage

    async for message in client.receive_messages():
        if isinstance(message, SystemMessage) and message.subtype == "init":
            observations.runtime_version = message.data.get("claude_code_version", "")
            observations.session_id = message.data.get("session_id")
            observations.visible_tools = set(message.data.get("tools", ()))
            observations.initialized.set()
        elif isinstance(message, ResultMessage):
            observations.session_id = message.session_id
            observations.tool_result_received.set()
            if message.terminal_reason in {"aborted_streaming", "aborted_tools"}:
                observations.interrupted_result_received.set()


def _user_message(prompt: str) -> dict[str, Any]:
    return {"type": "user", "message": {"role": "user", "content": prompt}}


def _write_baseline() -> dict[str, float]:
    baseline: dict[str, float] = {}
    for root in _WATCHED_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if _is_persisted(path) or _is_interpreter_bytecode(path) or not path.is_file():
                continue
            try:
                baseline[str(path)] = path.stat().st_mtime
            except OSError:
                continue
    return baseline


def _writes_outside_persisted_dirs(baseline: dict[str, float], session_started_at: float) -> set[str]:
    written: set[str] = set()
    for root in _WATCHED_ROOTS:
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if _is_persisted(path) or _is_interpreter_bytecode(path) or not path.is_file():
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            key = str(path)
            previous = baseline.get(key)
            newly_created = previous is None and mtime >= session_started_at
            modified_since_baseline = previous is not None and mtime > previous
            if newly_created or modified_since_baseline:
                written.add(key)
    return written


def _is_persisted(path: Path) -> bool:
    return any(path == directory or directory in path.parents for directory in _PERSISTED_DIRS)


def _is_interpreter_bytecode(path: Path) -> bool:
    """CPython bytecode caches are reproducible interpreter artifacts, not session
    writes. The Claude CLI is a node binary and emits no ``.pyc``; any that appear
    come from the probe's own Python imports, so they must not count as writes."""

    return path.suffix == ".pyc" or "__pycache__" in path.parts


def _lingering_runtime_processes() -> list[int]:
    lingering: list[int] = []
    proc_root = Path("/proc")
    if not proc_root.exists():
        return lingering
    self_pid = os.getpid()
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == self_pid:
            continue
        try:
            cmdline = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode(errors="ignore")
        except OSError:
            continue
        if "claude" in cmdline and "probe_workspace.py" not in cmdline:
            lingering.append(pid)
    return lingering


def _emit_container_result() -> int:
    try:
        payload = asyncio.run(_run_in_container())
    except Exception as error:
        print(f"app runtime probe failed inside container: {error!r}", file=sys.stderr)
        return 1
    print(_RESULT_PREFIX + json.dumps(payload))
    return 0


if __name__ == "__main__":
    if _CONTAINER_FLAG in sys.argv[1:]:
        raise SystemExit(_emit_container_result())
    raise SystemExit(f"run with {_CONTAINER_FLAG} inside the App image; use AppRuntimeProbe on the host")
