import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
DEV_DIR = REPO_ROOT / "dev"
TOKEN_ENV_SCRIPT = DEV_DIR / "_agent-node-control-token"
LAUNCHERS = ("start-api", "start-worker", "start-agent-node")


def _load_token(env: dict[str, str]) -> str:
    completed = subprocess.run(
        ["bash", "-c", f'source "{TOKEN_ENV_SCRIPT}" && printf %s "$AGENT_NODE_CONTROL_TOKEN"'],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return completed.stdout


def test_agent_node_control_token_defaults_for_local_development():
    env = os.environ.copy()
    env.pop("AGENT_NODE_CONTROL_TOKEN", None)

    assert _load_token(env) == "dev-node-control-token"


def test_agent_node_control_token_preserves_explicit_override():
    env = os.environ.copy()
    env["AGENT_NODE_CONTROL_TOKEN"] = "custom-control-token"

    assert _load_token(env) == "custom-control-token"


def test_api_worker_and_agent_node_share_the_token_initializer():
    for launcher in LAUNCHERS:
        script = (DEV_DIR / launcher).read_text(encoding="utf-8")
        assert 'source "$SCRIPT_DIR/_agent-node-control-token"' in script
        assert "dev-node-control-token" not in script
