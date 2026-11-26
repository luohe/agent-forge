from unittest.mock import Mock

import pytest

from core.entities.provider_entities import ProviderConfigType
from core.tools.custom_tool.header_credentials import (
    attach_runtime_headers,
    bind_header_secret_schema,
    mask_secret,
    prepare_api_credentials_for_storage,
    present_api_credentials,
    relax_single_header_secret,
)
from core.tools.custom_tool.provider import ApiToolProviderController
from core.tools.entities.tool_entities import ApiProviderAuthType
from tests.unit_tests.core.tools.test_custom_tool_provider import _db_provider


def test_prepare_flattens_multiple_headers():
    stored = prepare_api_credentials_for_storage(
        {
            "auth_type": "api_key_header",
            "headers": {"X-Caller-Id": "ms-knight", "X-Token": "token-value"},
        }
    )

    assert stored["header::X-Caller-Id"] == "ms-knight"
    assert stored["header::X-Token"] == "token-value"
    assert "headers" not in stored
    assert "api_key_value" not in stored


def test_prepare_restores_unchanged_masked_header():
    original = {"auth_type": "api_key_header", "header::X-Token": "real-token-value"}
    stored = prepare_api_credentials_for_storage(
        {
            "auth_type": "api_key_header",
            "headers": {"X-Token": mask_secret("real-token-value"), "X-Caller-Id": "ms-knight"},
        },
        original,
    )

    assert stored["header::X-Token"] == "real-token-value"
    assert stored["header::X-Caller-Id"] == "ms-knight"


def test_prepare_migrates_unchanged_legacy_header_with_prefix():
    original = {
        "auth_type": "api_key_header",
        "api_key_header": "Authorization",
        "api_key_value": "secret-token",
        "api_key_header_prefix": "bearer",
    }
    stored = prepare_api_credentials_for_storage(
        {"auth_type": "api_key_header", "headers": {"Authorization": mask_secret("secret-token")}},
        original,
    )

    assert stored["header::Authorization"] == "Bearer secret-token"
    assert "api_key_value" not in stored
    assert "api_key_header_prefix" not in stored


def test_prepare_keeps_legacy_single_header_payload():
    incoming = {
        "auth_type": "api_key_header",
        "api_key_header": "X-Api-Key",
        "api_key_value": "secret",
        "api_key_header_prefix": "custom",
    }

    assert prepare_api_credentials_for_storage(incoming) == incoming


def test_prepare_none_and_query_drop_header_secrets():
    assert prepare_api_credentials_for_storage(
        {"auth_type": "none", "headers": {"X-Token": "secret"}, "api_key_value": "secret"}
    ) == {"auth_type": "none"}
    stored = prepare_api_credentials_for_storage(
        {
            "auth_type": "api_key_query",
            "api_key_query_param": "key",
            "api_key_value": "secret",
            "headers": {"X-Token": "secret"},
            "header::X-Token": "secret",
        }
    )
    assert stored == {"auth_type": "api_key_query", "api_key_query_param": "key", "api_key_value": "secret"}


def test_present_and_runtime_headers():
    presented = present_api_credentials(
        {"auth_type": "api_key_header", "header::X-Token": "ab****en", "api_key_value": "ignored"}
    )
    assert presented["headers"] == {"X-Token": "ab****en"}
    assert "header::X-Token" not in presented

    legacy = present_api_credentials(
        {"auth_type": "api_key_header", "api_key_header": "X-Api-Key", "api_key_value": "se****et"}
    )
    assert legacy["headers"] == {"X-Api-Key": "se****et"}
    assert "headers" not in present_api_credentials({"auth_type": "api_key_query", "api_key_value": "se****et"})

    runtime = attach_runtime_headers(
        {
            "auth_type": "api_key_header",
            "api_key_header": "Authorization",
            "api_key_value": "abc",
            "api_key_header_prefix": "basic",
        }
    )
    assert runtime["headers"] == {"Authorization": "Basic abc"}
    assert attach_runtime_headers({"auth_type": "api_key_header", "header::X-Token": "plain"})["headers"] == {
        "X-Token": "plain"
    }


def test_prepare_restores_secret_when_header_is_renamed():
    original = {"auth_type": "api_key_header", "header::X-Token": "real-token-value"}
    stored = prepare_api_credentials_for_storage(
        {"auth_type": "api_key_header", "headers": {"X-Api-Key": mask_secret("real-token-value")}},
        original,
    )

    assert stored["header::X-Api-Key"] == "real-token-value"
    assert "header::X-Token" not in stored


def test_prepare_restores_renamed_legacy_header_with_prefix():
    original = {
        "auth_type": "api_key_header",
        "api_key_header": "Authorization",
        "api_key_value": "secret-token",
        "api_key_header_prefix": "bearer",
    }
    stored = prepare_api_credentials_for_storage(
        {"auth_type": "api_key_header", "headers": {"X-Api-Key": mask_secret("secret-token")}},
        original,
    )

    assert stored["header::X-Api-Key"] == "Bearer secret-token"


def test_prepare_does_not_guess_when_header_masks_collide():
    original = {"auth_type": "api_key_header", "header::A": "secret", "header::B": "token!"}
    mask = mask_secret("secret")
    stored = prepare_api_credentials_for_storage(
        {"auth_type": "api_key_header", "headers": {"C": mask, "D": mask}},
        original,
    )

    assert stored["header::C"] == mask
    assert stored["header::D"] == mask


def test_prepare_restores_unchanged_masked_query_and_legacy_secret():
    query = prepare_api_credentials_for_storage(
        {
            "auth_type": "api_key_query",
            "api_key_query_param": "key",
            "api_key_value": mask_secret("secret-token"),
        },
        {"auth_type": "api_key_query", "api_key_query_param": "key", "api_key_value": "secret-token"},
    )
    assert query["api_key_value"] == "secret-token"

    legacy = prepare_api_credentials_for_storage(
        {
            "auth_type": "api_key_header",
            "api_key_header": "Authorization",
            "api_key_value": mask_secret("secret-token"),
            "api_key_header_prefix": "bearer",
        },
        {
            "auth_type": "api_key_header",
            "api_key_header": "Authorization",
            "api_key_value": "secret-token",
            "api_key_header_prefix": "bearer",
        },
    )
    assert legacy["api_key_value"] == "secret-token"
    assert legacy["api_key_header_prefix"] == "bearer"


def test_prepare_rejects_case_insensitive_duplicate_headers():
    with pytest.raises(ValueError, match="duplicate header authorization"):
        prepare_api_credentials_for_storage(
            {
                "auth_type": "api_key_header",
                "headers": {"Authorization": "one", "authorization": "two"},
            }
        )


def test_prepare_rejects_empty_header_value():
    with pytest.raises(ValueError, match="header X-Token value is required"):
        prepare_api_credentials_for_storage({"auth_type": "api_key_header", "headers": {"X-Token": ""}})


def test_bind_and_relax_header_secret_schema():
    provider = _db_provider()
    controller = ApiToolProviderController.from_db(provider, ApiProviderAuthType.API_KEY_HEADER, session=Mock())
    credentials = {"header::X-Caller-Id": "ms-knight"}
    bind_header_secret_schema(controller, credentials)
    secret = next(item for item in controller.entity.credentials_schema if item.name == "header::X-Caller-Id")
    assert secret.type == ProviderConfigType.SECRET_INPUT

    value_field = next(item for item in controller.entity.credentials_schema if item.name == "api_key_value")
    assert value_field.required is True
    relax_single_header_secret(controller, credentials)
    assert value_field.required is False
