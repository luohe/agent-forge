import os

import pytest
from flask import Flask
from packaging.version import Version
from yarl import URL

from configs.app_config import DifyConfig


def _clear_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in tuple(os.environ):
        monkeypatch.delenv(name)


def _set_basic_config_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_environment(monkeypatch)
    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")


def test_dify_config_keeps_secret_key_empty_when_missing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _set_basic_config_env(monkeypatch)
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setenv("OPENDAL_FS_ROOT", str(tmp_path))

    config = DifyConfig(_env_file=None)

    assert config.SECRET_KEY == ""
    assert not hasattr(config, "OPENDAL_FS_ROOT")
    assert not (tmp_path / ".dify_secret_key").exists()


def test_agent_node_control_token_is_secure_by_default_and_reads_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_basic_config_env(monkeypatch)
    config = DifyConfig(_env_file=None)
    assert config.AGENT_NODE_CONTROL_TOKEN == ""

    monkeypatch.setenv("AGENT_NODE_CONTROL_TOKEN", "node-control-secret")
    config = DifyConfig(_env_file=None)
    assert config.AGENT_NODE_CONTROL_TOKEN == "node-control-secret"


def test_dify_config_preserves_explicit_secret_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    _set_basic_config_env(monkeypatch)
    monkeypatch.setenv("SECRET_KEY", "explicit")
    monkeypatch.setenv("OPENDAL_FS_ROOT", str(tmp_path))

    config = DifyConfig(_env_file=None)

    assert config.SECRET_KEY == "explicit"
    assert not (tmp_path / ".dify_secret_key").exists()


def test_dify_config(monkeypatch: pytest.MonkeyPatch):
    # clear system environment variables
    _clear_environment(monkeypatch)

    # Set environment variables using monkeypatch
    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("HTTP_REQUEST_MAX_WRITE_TIMEOUT", "30")  # Custom value for testing
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")
    monkeypatch.setenv("HTTP_REQUEST_MAX_READ_TIMEOUT", "300")  # Custom value for testing

    # load dotenv file with pydantic-settings
    # Disable `.env` loading to ensure test stability across environments
    config = DifyConfig(_env_file=None)

    # constant values
    assert config.COMMIT_SHA == ""

    # default values
    assert config.EDITION == "SELF_HOSTED"
    assert config.API_COMPRESSION_ENABLED is False
    assert config.SENTRY_TRACES_SAMPLE_RATE == 1.0
    assert config.TEMPLATE_TRANSFORM_MAX_LENGTH == 400_000
    assert config.AGENT_WORKSPACE_FILE_MAX_BYTES == 15 * 1024 * 1024

    # annotated field with custom configured value
    assert config.HTTP_REQUEST_MAX_READ_TIMEOUT == 300

    # annotated field with custom configured value
    assert config.HTTP_REQUEST_MAX_WRITE_TIMEOUT == 30

    # values from pyproject.toml
    assert Version(config.project.version) >= Version("1.0.0")


def test_new_user_default_plugin_ids_are_parsed_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_basic_config_env(monkeypatch)
    monkeypatch.setenv(
        "NEW_USER_DEFAULT_PLUGIN_IDS",
        "langgenius/openai, langgenius/gemini",
    )

    config = DifyConfig(_env_file=None)

    assert config.NEW_USER_DEFAULT_PLUGIN_ID_LIST == [
        "langgenius/openai",
        "langgenius/gemini",
    ]


def test_agent_workspace_file_max_bytes_reads_positive_custom_value(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_basic_config_env(monkeypatch)
    monkeypatch.setenv("AGENT_WORKSPACE_FILE_MAX_BYTES", "4096")

    config = DifyConfig(_env_file=None)

    assert config.AGENT_WORKSPACE_FILE_MAX_BYTES == 4096


def test_agent_workspace_file_max_bytes_rejects_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_basic_config_env(monkeypatch)
    monkeypatch.setenv("AGENT_WORKSPACE_FILE_MAX_BYTES", "0")

    with pytest.raises(ValueError):
        DifyConfig(_env_file=None)


def test_plugin_remote_install_port_rejects_host_port_spec(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 'host:port' compose publish spec must produce an actionable error, not an opaque int_parsing traceback."""
    _set_basic_config_env(monkeypatch)
    monkeypatch.setenv("PLUGIN_REMOTE_INSTALL_PORT", "127.0.0.1:5003")

    with pytest.raises(ValueError, match="must be a bare port number"):
        DifyConfig(_env_file=None)


def test_plugin_remote_install_port_accepts_bare_port(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_basic_config_env(monkeypatch)
    monkeypatch.setenv("PLUGIN_REMOTE_INSTALL_PORT", "5003")

    config = DifyConfig(_env_file=None)

    assert config.PLUGIN_REMOTE_INSTALL_PORT == 5003


def test_new_user_default_models_are_parsed_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_basic_config_env(monkeypatch)
    monkeypatch.setenv(
        "NEW_USER_DEFAULT_MODELS",
        (
            "llm:langgenius/openai/openai:gpt-4o-mini, "
            "text-embedding:langgenius/openai/openai:text-embedding-3-small, "
            "rerank:langgenius/ollama/ollama:reranker:latest"
        ),
    )

    config = DifyConfig(_env_file=None)

    assert config.NEW_USER_DEFAULT_MODEL_LIST == [
        ("llm", "langgenius/openai/openai", "gpt-4o-mini"),
        ("text-embedding", "langgenius/openai/openai", "text-embedding-3-small"),
        ("rerank", "langgenius/ollama/ollama", "reranker:latest"),
    ]


def test_new_user_default_models_reject_duplicate_model_types(monkeypatch: pytest.MonkeyPatch) -> None:
    _set_basic_config_env(monkeypatch)
    monkeypatch.setenv(
        "NEW_USER_DEFAULT_MODELS",
        "llm:langgenius/openai/openai:gpt-4o-mini,llm:langgenius/anthropic/anthropic:claude-sonnet-4",
    )

    config = DifyConfig(_env_file=None)

    with pytest.raises(ValueError, match="duplicate model type: llm"):
        _ = config.NEW_USER_DEFAULT_MODEL_LIST


def test_http_timeout_defaults(monkeypatch: pytest.MonkeyPatch):
    """Test that HTTP timeout defaults are correctly set"""
    # clear system environment variables
    _clear_environment(monkeypatch)

    # Set minimal required env vars
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")

    # Disable `.env` loading to ensure test stability across environments
    config = DifyConfig(_env_file=None)

    # Verify default timeout values
    assert config.HTTP_REQUEST_MAX_CONNECT_TIMEOUT == 10
    assert config.HTTP_REQUEST_MAX_READ_TIMEOUT == 600
    assert config.HTTP_REQUEST_MAX_WRITE_TIMEOUT == 600


def test_internal_files_url_falls_back_to_server_console_api_url(monkeypatch: pytest.MonkeyPatch):
    _clear_environment(monkeypatch)
    monkeypatch.setenv("SERVER_CONSOLE_API_URL", "http://api:5001")

    config = DifyConfig(_env_file=None)

    assert config.INTERNAL_FILES_URL == "http://api:5001"


def test_internal_files_url_prefers_explicit_value(monkeypatch: pytest.MonkeyPatch):
    _clear_environment(monkeypatch)
    monkeypatch.setenv("INTERNAL_FILES_URL", "http://files-internal:5001")
    monkeypatch.setenv("SERVER_CONSOLE_API_URL", "http://api:5001")

    config = DifyConfig(_env_file=None)

    assert config.INTERNAL_FILES_URL == "http://files-internal:5001"


# NOTE: If there is a `.env` file in your Workspace, this test might not succeed as expected.
# This is due to `pymilvus` loading all the variables from the `.env` file into `os.environ`.
def test_flask_configs(monkeypatch: pytest.MonkeyPatch):
    flask_app = Flask("app")
    # clear system environment variables
    _clear_environment(monkeypatch)

    # Set environment variables using monkeypatch
    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")
    monkeypatch.setenv("WEB_API_CORS_ALLOW_ORIGINS", "http://127.0.0.1:3000,*")
    monkeypatch.setenv("CODE_EXECUTION_ENDPOINT", "http://127.0.0.1:8194/")

    # Disable `.env` loading to ensure test stability across environments
    flask_app.config.from_mapping(DifyConfig(_env_file=None).model_dump())
    config = flask_app.config

    # configs read from pydantic-settings
    assert config["LOG_LEVEL"] == "INFO"
    assert config["COMMIT_SHA"] == ""
    assert config["EDITION"] == "SELF_HOSTED"
    assert config["API_COMPRESSION_ENABLED"] is False
    assert config["SENTRY_TRACES_SAMPLE_RATE"] == 1.0

    # value from env file
    assert config["CONSOLE_API_URL"] == "https://example.com"
    # fallback to alias choices value as CONSOLE_API_URL
    assert config["FILES_URL"] == "https://example.com"

    assert config["SQLALCHEMY_DATABASE_URI"] == "postgresql://postgres:postgres@localhost:5432/dify"
    assert config["SQLALCHEMY_ENGINE_OPTIONS"] == {
        "connect_args": {
            "options": "-c timezone=UTC",
        },
        "max_overflow": 10,
        "pool_pre_ping": False,
        "pool_recycle": 3600,
        "pool_size": 30,
        "pool_use_lifo": False,
        "pool_timeout": 30,
        "pool_reset_on_return": "rollback",
    }

    assert config["CONSOLE_WEB_URL"] == "https://example.com"
    assert config["CONSOLE_CORS_ALLOW_ORIGINS"] == ["https://example.com"]
    assert config["WEB_API_CORS_ALLOW_ORIGINS"] == ["http://127.0.0.1:3000", "*"]

    assert str(config["CODE_EXECUTION_ENDPOINT"]) == "http://127.0.0.1:8194/"
    assert str(URL(str(config["CODE_EXECUTION_ENDPOINT"])) / "v1") == "http://127.0.0.1:8194/v1"


def test_inner_api_config_exist(monkeypatch: pytest.MonkeyPatch):
    # Set environment variables using monkeypatch
    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")
    monkeypatch.setenv("INNER_API_KEY", "test-inner-api-key")

    config = DifyConfig()
    assert config.INNER_API is False
    assert isinstance(config.INNER_API_KEY, str)
    assert len(config.INNER_API_KEY) > 0


def test_db_extras_options_merging(monkeypatch: pytest.MonkeyPatch):
    """Test that DB_EXTRAS options are merged with the default timezone startup option."""
    # Set environment variables
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")
    monkeypatch.setenv("DB_EXTRAS", "options=-c search_path=myschema")

    # Create config
    config = DifyConfig()

    options = config.SQLALCHEMY_ENGINE_OPTIONS["connect_args"]["options"]
    assert "search_path=myschema" in options
    assert "timezone=UTC" in options


def test_db_session_timezone_override_can_disable_app_level_timezone_injection(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")
    monkeypatch.setenv("DB_EXTRAS", "options=-c search_path=myschema")
    monkeypatch.setenv("DB_SESSION_TIMEZONE_OVERRIDE", "")

    config = DifyConfig()

    assert config.SQLALCHEMY_ENGINE_OPTIONS["connect_args"] == {
        "options": "-c search_path=myschema",
    }


def test_pubsub_redis_url_default(monkeypatch: pytest.MonkeyPatch):
    _clear_environment(monkeypatch)

    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")
    monkeypatch.setenv("REDIS_HOST", "redis.example.com")
    monkeypatch.setenv("REDIS_PORT", "6380")
    monkeypatch.setenv("REDIS_USERNAME", "user")
    monkeypatch.setenv("REDIS_PASSWORD", "pass@word")
    monkeypatch.setenv("REDIS_DB", "2")
    monkeypatch.setenv("REDIS_USE_SSL", "true")

    config = DifyConfig()

    assert config.normalized_pubsub_redis_url == "rediss://user:pass%40word@redis.example.com:6380/2"
    assert config.PUBSUB_REDIS_CHANNEL_TYPE == "pubsub"


def test_pubsub_redis_url_override(monkeypatch: pytest.MonkeyPatch):
    _clear_environment(monkeypatch)

    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")
    monkeypatch.setenv("PUBSUB_REDIS_URL", "redis://pubsub-host:6381/5")

    config = DifyConfig()

    assert config.normalized_pubsub_redis_url == "redis://pubsub-host:6381/5"


def test_pubsub_redis_url_required_when_default_unavailable(monkeypatch: pytest.MonkeyPatch):
    _clear_environment(monkeypatch)

    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")
    monkeypatch.setenv("REDIS_HOST", "")

    with pytest.raises(ValueError, match="PUBSUB_REDIS_URL must be set"):
        _ = DifyConfig().normalized_pubsub_redis_url


def test_dify_config_exposes_redis_key_prefix_default(monkeypatch: pytest.MonkeyPatch):
    _clear_environment(monkeypatch)

    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")

    config = DifyConfig(_env_file=None)

    assert config.REDIS_KEY_PREFIX == ""


def test_dify_config_reads_redis_key_prefix_from_env(monkeypatch: pytest.MonkeyPatch):
    _clear_environment(monkeypatch)

    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")
    monkeypatch.setenv("REDIS_KEY_PREFIX", "enterprise-a")

    config = DifyConfig(_env_file=None)

    assert config.REDIS_KEY_PREFIX == "enterprise-a"


@pytest.mark.parametrize(
    ("broker_url", "expected_host", "expected_port", "expected_username", "expected_password", "expected_db"),
    [
        ("redis://localhost:6379/1", "localhost", 6379, None, None, "1"),
        ("redis://:password@localhost:6379/1", "localhost", 6379, None, "password", "1"),
        ("redis://:mypass%23123@localhost:6379/1", "localhost", 6379, None, "mypass#123", "1"),
        ("redis://user:pass%40word@redis-host:6380/2", "redis-host", 6380, "user", "pass@word", "2"),
        ("redis://admin:complex%23pass%40word@127.0.0.1:6379/0", "127.0.0.1", 6379, "admin", "complex#pass@word", "0"),
        (
            "redis://user%40domain:secret%23123@redis.example.com:6380/3",
            "redis.example.com",
            6380,
            "user@domain",
            "secret#123",
            "3",
        ),
        # Password containing %23 substring (double encoding scenario)
        ("redis://:mypass%2523@localhost:6379/1", "localhost", 6379, None, "mypass%23", "1"),
        # Username and password both containing encoded characters
        ("redis://user%2525%40:pass%2523@localhost:6379/1", "localhost", 6379, "user%25@", "pass%23", "1"),
    ],
)
def test_celery_broker_url_with_special_chars_password(
    monkeypatch: pytest.MonkeyPatch,
    broker_url,
    expected_host,
    expected_port,
    expected_username,
    expected_password,
    expected_db,
):
    """Test that CELERY_BROKER_URL with various formats are handled correctly."""
    from kombu.utils.url import parse_url

    # clear system environment variables
    _clear_environment(monkeypatch)

    # Set up basic required environment variables (following existing pattern)
    monkeypatch.setenv("CONSOLE_API_URL", "https://example.com")
    monkeypatch.setenv("CONSOLE_WEB_URL", "https://example.com")
    monkeypatch.setenv("DB_TYPE", "postgresql")
    monkeypatch.setenv("DB_USERNAME", "postgres")
    monkeypatch.setenv("DB_PASSWORD", "postgres")
    monkeypatch.setenv("DB_HOST", "localhost")
    monkeypatch.setenv("DB_PORT", "5432")
    monkeypatch.setenv("DB_DATABASE", "dify")

    # Set the CELERY_BROKER_URL to test
    monkeypatch.setenv("CELERY_BROKER_URL", broker_url)

    # Create config and verify the URL is stored correctly
    config = DifyConfig()
    assert broker_url == config.CELERY_BROKER_URL

    # Test actual parsing behavior using kombu's parse_url (same as production)
    redis_config = parse_url(config.CELERY_BROKER_URL)

    # Verify the parsing results match expectations (using kombu's field names)
    assert redis_config["hostname"] == expected_host
    assert redis_config["port"] == expected_port
    assert redis_config["userid"] == expected_username  # kombu uses 'userid' not 'username'
    assert redis_config["password"] == expected_password
    assert redis_config["virtual_host"] == expected_db  # kombu uses 'virtual_host' not 'db'


class TestJdSsoConfig:
    """B1.5 — Graceful degradation (D-7) for JD SSO config.

    The 6 ``JD_SSO_*`` keys live in :class:`AuthConfig` and are strictly optional:
    - ``JD_SSO_ENABLED=true`` requires KEY/TOKEN/APP_URL to be non-empty.
    - Partial configuration does NOT raise; instead a single WARNING is logged
      at ``configs.feature`` (never carrying plaintext credentials), and the
      sso endpoints + signin button are gated off downstream.
    """

    def test_jd_sso_disabled_by_default_emits_no_warning(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _set_basic_config_env(monkeypatch)
        with caplog.at_level("WARNING", logger="configs.feature"):
            config = DifyConfig(_env_file=None)

        assert config.JD_SSO_ENABLED is False
        assert config.JD_SSO_KEY == ""
        assert config.JD_SSO_TOKEN == ""
        assert config.JD_SSO_APP_URL == ""
        assert config.JD_SSO_COOKIE_NAME == "sso.jd.com"
        assert config.JD_SSO_LOGIN_URL == "https://ssa.jd.com/sso/login"
        assert not caplog.records

    def test_jd_sso_partially_configured_warns_but_does_not_raise(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _set_basic_config_env(monkeypatch)
        monkeypatch.setenv("JD_SSO_ENABLED", "true")
        monkeypatch.setenv("JD_SSO_KEY", "test3")  # KEY set, TOKEN and APP_URL missing
        with caplog.at_level("WARNING", logger="configs.feature"):
            config = DifyConfig(_env_file=None)

        assert config.JD_SSO_ENABLED is True
        warnings = [r for r in caplog.records if r.levelname == "WARNING"]
        assert len(warnings) == 1
        msg = warnings[0].getMessage()
        assert "JD_SSO" in msg
        # The log line must not leak the configured credential value
        assert "test3" not in msg

    @pytest.mark.parametrize(
        "missing_field",
        ["JD_SSO_KEY", "JD_SSO_TOKEN", "JD_SSO_APP_URL"],
    )
    def test_jd_sso_every_missing_piece_warns_independently(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, missing_field: str
    ) -> None:
        _set_basic_config_env(monkeypatch)
        monkeypatch.setenv("JD_SSO_ENABLED", "true")
        present = {
            # Distinctive sentinel values that should never appear as substrings of any warning text.
            "JD_SSO_KEY": "sentinel-key-9228310122",
            "JD_SSO_TOKEN": "sentinel-token-655019abb2",
            "JD_SSO_APP_URL": "https://ssa-SENTINEL-99x.example.invalid/",
        }
        present.pop(missing_field)
        for k, v in present.items():
            monkeypatch.setenv(k, v)
        with caplog.at_level("WARNING", logger="configs.feature"):
            DifyConfig(_env_file=None)

        warnings = [r for r in caplog.records if r.levelname == "WARNING"]
        assert len(warnings) == 1
        # No credential value leaks into the log
        for v in present.values():
            assert v not in warnings[0].getMessage()

    def test_jd_sso_fully_configured_emits_no_warning(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _set_basic_config_env(monkeypatch)
        monkeypatch.setenv("JD_SSO_ENABLED", "true")
        monkeypatch.setenv("JD_SSO_KEY", "test3")
        monkeypatch.setenv("JD_SSO_TOKEN", "347c6161e79f4b6a8873202dd5fe7e8f")
        monkeypatch.setenv("JD_SSO_APP_URL", "https://ssa.jdtest.net/")
        with caplog.at_level("WARNING", logger="configs.feature"):
            config = DifyConfig(_env_file=None)

        assert config.JD_SSO_ENABLED is True
        assert config.JD_SSO_KEY == "test3"
        assert config.JD_SSO_TOKEN == "347c6161e79f4b6a8873202dd5fe7e8f"
        assert config.JD_SSO_APP_URL == "https://ssa.jdtest.net/"
        assert not caplog.records
