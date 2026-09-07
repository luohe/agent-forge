"""Task 0 container contract: App image builds and Probe #1 holds.

Probe #1 freezes the "claude/ is the only config write point" conclusion that
Tasks 5/7/9 depend on: inside the built App image, a full Claude Agent SDK
session must write only under the persisted directories ``/app-data/workspace``
and ``/app-data/claude``. The heavy lifting lives in
``fixtures/probe_workspace.py``; this module holds the frozen assertions.

Run explicitly (never in the default unit run):

    docker build -f api/Dockerfile -t agentforge-app-probe api
    uv run --project api pytest \
        api/tests/integration_tests/agent_sdk/test_app_runtime_probe.py \
        -m app_runtime_probe -q
"""

import importlib.metadata
import shutil
import subprocess

import pytest

from .fixtures.probe_workspace import AppRuntimeProbe

pytestmark = pytest.mark.anyio

_PROBE_IMAGE = "agentforge-app-probe"


def _image_available() -> bool:
    docker = shutil.which("docker")
    if docker is None:
        return False
    inspect = subprocess.run(
        [docker, "image", "inspect", _PROBE_IMAGE],
        capture_output=True,
        text=True,
    )
    return inspect.returncode == 0


@pytest.fixture
def app_runtime_probe() -> AppRuntimeProbe:
    if not _image_available():
        pytest.skip(
            f"App runtime image {_PROBE_IMAGE!r} not found; "
            f"build it first: docker build -f api/Dockerfile -t {_PROBE_IMAGE} api"
        )
    return AppRuntimeProbe(_PROBE_IMAGE)


@pytest.mark.app_runtime_probe
async def test_claude_writes_only_persisted_dirs(app_runtime_probe):
    result = await app_runtime_probe.run()
    assert importlib.metadata.version("claude-agent-sdk") == "0.2.152"
    assert result.runtime_version == "2.1.259"
    # Probe #1：claude/ 与 workspace/ 之外无写入
    assert result.writes_outside_persisted_dirs is False
    assert result.visible_tools >= {"Read", "Write", "Edit", "Grep", "Glob", "Bash"}
    assert result.resumed is True
    assert result.stopped_cleanly is True
    assert result.no_orphan_procs is True
