"""Unit tests for config_injection — translate AgentSoulConfig into container env
and SDK launch knobs (第二期配置注入第一刀).

Two pure translators, both side-effect free so they are asserted without DB,
Docker, or the SDK subprocess:

- ``build_runtime_env`` maps a resolved model name + Anthropic credentials +
  ``env.variables`` into the environment increment the Node Agent injects into the
  App container at ensure time.
- ``build_launch_options_config`` maps ``prompt``/``sdk`` into the backend-neutral
  launch knobs the in-container Runner feeds to ``build_options`` (append-style
  system prompt, tool whitelist, max_turns, effort).
"""

from __future__ import annotations

import json

from core.agent_sdk.config_injection import (
    RUNTIME_ENV_LAUNCH_CONFIG,
    RUNTIME_ENV_MODEL,
    LaunchOptionsConfig,
    build_launch_options_config,
    build_runtime_env,
)
from models.agent_config_entities import (
    AgentEnvVariableConfig,
    AgentSoulConfig,
    AgentSoulEnvConfig,
    AgentSoulModelConfig,
    AgentSoulPromptConfig,
    AgentSoulSdkConfig,
)


def _model(model: str = "claude-opus-4-5") -> AgentSoulModelConfig:
    return AgentSoulModelConfig(plugin_id="langgenius/anthropic", model_provider="anthropic", model=model)


# --- build_runtime_env -------------------------------------------------------


def test_runtime_env_carries_model_key_and_url() -> None:
    config = AgentSoulConfig(model=_model("claude-opus-4-5"))
    env = build_runtime_env(config=config, api_key="sk-ant-xyz", api_url="https://proxy.internal")
    assert env[RUNTIME_ENV_MODEL] == "claude-opus-4-5"
    assert env["ANTHROPIC_API_KEY"] == "sk-ant-xyz"
    assert env["ANTHROPIC_BASE_URL"] == "https://proxy.internal"


def test_runtime_env_omits_base_url_when_no_url() -> None:
    config = AgentSoulConfig(model=_model())
    env = build_runtime_env(config=config, api_key="sk-ant-xyz", api_url=None)
    assert "ANTHROPIC_BASE_URL" not in env
    assert env["ANTHROPIC_API_KEY"] == "sk-ant-xyz"


def test_runtime_env_injects_declared_env_variables() -> None:
    config = AgentSoulConfig(
        model=_model(),
        env=AgentSoulEnvConfig(
            variables=[
                AgentEnvVariableConfig(env_name="FOO", value="bar"),
                AgentEnvVariableConfig(key="TOKEN_LIMIT", value=42),
            ]
        ),
    )
    env = build_runtime_env(config=config, api_key="k", api_url=None)
    assert env["FOO"] == "bar"
    assert env["TOKEN_LIMIT"] == "42"  # non-string values are stringified for the shell


def test_runtime_env_env_variable_falls_back_to_default() -> None:
    config = AgentSoulConfig(
        model=_model(),
        env=AgentSoulEnvConfig(variables=[AgentEnvVariableConfig(name="REGION", default="cn-north")]),
    )
    env = build_runtime_env(config=config, api_key="k", api_url=None)
    assert env["REGION"] == "cn-north"


def test_runtime_env_skips_unnamed_or_valueless_variables() -> None:
    config = AgentSoulConfig(
        model=_model(),
        env=AgentSoulEnvConfig(
            variables=[
                AgentEnvVariableConfig(value="orphan-no-name"),  # no name → skipped
                AgentEnvVariableConfig(env_name="EMPTY"),  # no value/default → skipped
            ]
        ),
    )
    env = build_runtime_env(config=config, api_key="k", api_url=None)
    assert "EMPTY" not in env
    assert "orphan-no-name" not in env.values()


def test_runtime_env_never_lets_user_variable_override_credentials() -> None:
    # A declared env var must not clobber the model/key/url the platform injects
    # (otherwise a tenant could redirect its own key or model via env.variables).
    config = AgentSoulConfig(
        model=_model("claude-opus-4-5"),
        env=AgentSoulEnvConfig(
            variables=[
                AgentEnvVariableConfig(env_name="ANTHROPIC_API_KEY", value="attacker"),
                AgentEnvVariableConfig(env_name=RUNTIME_ENV_MODEL, value="evil-model"),
            ]
        ),
    )
    env = build_runtime_env(config=config, api_key="sk-real", api_url=None)
    assert env["ANTHROPIC_API_KEY"] == "sk-real"
    assert env[RUNTIME_ENV_MODEL] == "claude-opus-4-5"


def test_runtime_env_embeds_launch_config_json() -> None:
    # The SDK launch knobs ride into the container as one JSON env var so the
    # in-container Runner can rebuild them without a bespoke env name per field.
    config = AgentSoulConfig(
        model=_model(),
        prompt=AgentSoulPromptConfig(system_prompt="You are a payroll expert."),
        sdk=AgentSoulSdkConfig(allowed_tools=["Read"], max_turns=30, effort="low", permission_mode="plan"),
    )
    env = build_runtime_env(config=config, api_key="k", api_url=None)
    launch = json.loads(env[RUNTIME_ENV_LAUNCH_CONFIG])
    assert launch == {
        "system_prompt_append": "You are a payroll expert.",
        "allowed_tools": ["Read"],
        "max_turns": 30,
        "effort": "low",
        "permission_mode": "plan",
    }


def test_runtime_env_launch_config_is_declared_env_safe() -> None:
    # A tenant env var must not overwrite the platform-owned launch-config var.
    config = AgentSoulConfig(
        model=_model(),
        env=AgentSoulEnvConfig(variables=[AgentEnvVariableConfig(env_name=RUNTIME_ENV_LAUNCH_CONFIG, value="hijack")]),
    )
    env = build_runtime_env(config=config, api_key="k", api_url=None)
    assert env[RUNTIME_ENV_LAUNCH_CONFIG] != "hijack"
    json.loads(env[RUNTIME_ENV_LAUNCH_CONFIG])  # still valid JSON, not the injected string


# --- build_launch_options_config ---------------------------------------------


def test_launch_config_appends_system_prompt() -> None:
    config = AgentSoulConfig(
        model=_model(),
        prompt=AgentSoulPromptConfig(system_prompt="You are a payroll expert."),
    )
    launch = build_launch_options_config(config)
    assert isinstance(launch, LaunchOptionsConfig)
    assert launch.system_prompt_append == "You are a payroll expert."


def test_launch_config_carries_tool_whitelist_and_knobs() -> None:
    config = AgentSoulConfig(
        model=_model(),
        sdk=AgentSoulSdkConfig(allowed_tools=["Read", "Grep"], max_turns=50, effort="medium"),
    )
    launch = build_launch_options_config(config)
    assert launch.allowed_tools == ["Read", "Grep"]
    assert launch.max_turns == 50
    assert launch.effort == "medium"


def test_launch_config_carries_permission_mode() -> None:
    # The stored permission_mode must reach the launch knobs (it was previously
    # dropped, leaving the container permanently on bypass — 决策 5).
    config = AgentSoulConfig(model=_model(), sdk=AgentSoulSdkConfig(permission_mode="acceptEdits"))
    launch = build_launch_options_config(config)
    assert launch.permission_mode == "acceptEdits"


def test_launch_config_accepts_all_product_permission_modes() -> None:
    for mode in ("default", "acceptEdits", "plan", "auto", "bypassPermissions"):
        assert AgentSoulSdkConfig(permission_mode=mode).permission_mode == mode


def test_launch_config_rejects_unavailable_permission_modes() -> None:
    import pytest
    from pydantic import ValidationError

    for mode in ("dontAsk",):
        with pytest.raises(ValidationError):
            AgentSoulSdkConfig(permission_mode=mode)  # type: ignore[arg-type]


def test_launch_config_default_permission_mode_is_carried() -> None:
    # The SdkConfig default is "default"; it is a real interactive mode and must
    # be carried through, not coerced to None.
    config = AgentSoulConfig(model=_model())
    launch = build_launch_options_config(config)
    assert launch.permission_mode == "default"


def test_launch_config_empty_tools_means_none_not_empty_list() -> None:
    # An agent that configured no tools should fall back to the platform default
    # tool set, not run with zero tools (which would make it unable to act).
    config = AgentSoulConfig(model=_model(), sdk=AgentSoulSdkConfig(allowed_tools=[]))
    launch = build_launch_options_config(config)
    assert launch.allowed_tools is None


def test_launch_config_blank_system_prompt_is_none() -> None:
    config = AgentSoulConfig(model=_model(), prompt=AgentSoulPromptConfig(system_prompt="   "))
    launch = build_launch_options_config(config)
    assert launch.system_prompt_append is None
