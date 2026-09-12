"""Unit tests for the agent_runner entrypoint (in-container composition root).

Drives ``build_registry`` / ``load_launch_config`` directly so the wiring from
injected env → per-Session ``ClaudeAgentOptions`` is asserted without a real SDK
subprocess or aiohttp server. What matters here: the per-agent launch knobs
(system prompt append, tool whitelist, turn/effort caps) resolved by the control
plane and forwarded as one JSON env var reach ``build_options`` for every Session.
"""

from __future__ import annotations

from entrypoints.agent_runner import build_registry, load_launch_config


def _options_for(session_id: str, **kwargs):
    registry = build_registry(
        workspace="/app-data/workspace",
        claude_config_dir="/app-data/claude",
        model="claude-opus-4-5",
        **kwargs,
    )
    # SessionRegistry stores the options_factory; call it the way the actor does.
    return registry._options_factory(session_id)  # type: ignore[attr-defined]


def test_registry_without_launch_config_keeps_defaults() -> None:
    options = _options_for("s1")
    assert options.model == "claude-opus-4-5"
    # Visible tools plus the always-on todo Task* set land in the default launch.
    assert {"Read", "Write", "Edit", "Grep", "Glob", "Bash", "WebSearch", "WebFetch", "Agent"} <= set(options.tools)
    assert {"TaskCreate", "TaskUpdate", "TaskGet", "TaskList"} <= set(options.allowed_tools)
    assert options.system_prompt is None
    assert options.max_turns is None


def test_registry_applies_launch_config_to_options() -> None:
    launch = {
        "system_prompt_append": "You are a payroll expert.",
        "allowed_tools": ["Read", "Grep"],
        "max_turns": 50,
        "effort": "medium",
        "permission_mode": "bypassPermissions",
    }
    options = _options_for("s1", launch_config=launch)
    assert options.system_prompt == {
        "type": "preset",
        "preset": "claude_code",
        "append": "You are a payroll expert.",
    }
    # The whitelist narrows the visible set; the always-on todo Task* tools are
    # still injected so a narrowed whitelist never strands the agent's todo tools.
    assert set(options.allowed_tools) == {"Read", "Grep", "TaskCreate", "TaskUpdate", "TaskGet", "TaskList"}
    assert options.max_turns == 50
    assert options.effort == "medium"
    assert options.permission_mode == "bypassPermissions"


def test_load_launch_config_parses_env_json() -> None:
    raw = '{"system_prompt_append": "hi", "allowed_tools": ["Read"], "max_turns": 10, "effort": "high"}'
    launch = load_launch_config(raw)
    assert launch == {
        "system_prompt_append": "hi",
        "allowed_tools": ["Read"],
        "max_turns": 10,
        "effort": "high",
    }


def test_load_launch_config_tolerates_missing_or_bad_env() -> None:
    # A missing env var (None) or malformed JSON must not crash the Runner boot;
    # the agent simply launches with container defaults.
    assert load_launch_config(None) is None
    assert load_launch_config("") is None
    assert load_launch_config("not-json") is None
    assert load_launch_config("[1,2,3]") is None  # not an object → ignored
