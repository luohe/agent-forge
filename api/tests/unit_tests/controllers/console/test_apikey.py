from __future__ import annotations

import inspect
from collections.abc import Callable
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock, patch

import pytest
from pydantic import ValidationError
from werkzeug.exceptions import BadRequest, Forbidden

from controllers.console.apikey import (
    ApiKeyCreatePayload,
    AppApiKeyListResource,
    BaseApiKeyListResource,
    BaseApiKeyResource,
    _mask_olb_token,
)
from models import Account
from models.account import AccountStatus, TenantAccountRole
from models.enums import ApiTokenType
from models.model import ApiToken, App


def _make_list_resource() -> BaseApiKeyListResource:
    resource = BaseApiKeyListResource()
    resource.resource_type = ApiTokenType.APP
    resource.resource_model = App
    resource.resource_id_field = "app_id"
    resource.token_prefix = "app-"
    return resource


def _make_key_resource() -> BaseApiKeyResource:
    resource = BaseApiKeyResource()
    resource.resource_type = ApiTokenType.APP
    resource.resource_model = App
    resource.resource_id_field = "app_id"
    return resource


def _make_account(role: TenantAccountRole) -> Account:
    account = Account(
        name="Test User",
        email=f"{role.value}@example.com",
        status=AccountStatus.ACTIVE,
    )
    account.id = f"{role.value}-user"
    account.role = role
    return account


def test_list_api_keys_uses_injected_session_and_tenant_id() -> None:
    resource = _make_list_resource()
    raw_get = cast(
        Callable[[BaseApiKeyListResource, object, str, str], dict[str, object]],
        inspect.unwrap(BaseApiKeyListResource.get),
    )
    session = MagicMock()
    session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
    api_key = SimpleNamespace(
        id="key-1",
        type=ApiTokenType.APP,
        token="app-token",
        last_used_at=None,
        created_at=None,
    )
    session.scalars.return_value.all.return_value = [api_key]

    result = raw_get(resource, session, "app-1", "tenant-1")

    session.execute.assert_called_once()
    session.scalars.assert_called_once()
    assert result == {
        "data": [
            {
                "id": "key-1",
                "type": "app",
                "token": "app-token",
                "name": None,
                "last_used_at": None,
                "created_at": None,
            }
        ]
    }


def test_create_api_key_uses_injected_session_and_tenant_id() -> None:
    resource = _make_list_resource()
    raw_post = cast(
        Callable[[BaseApiKeyListResource, object, str, str], tuple[dict[str, object], int]],
        inspect.unwrap(BaseApiKeyListResource.post),
    )
    session = MagicMock()
    session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
    session.scalar.return_value = 0

    def add_api_token(api_token: ApiToken) -> None:
        api_token.id = "key-1"

    with patch(
        "controllers.console.apikey.ApiToken.generate_api_key", return_value="app-generated-token"
    ) as generate_api_key:
        session.add.side_effect = add_api_token

        result, status = raw_post(resource, session, "app-1", "tenant-1")

    assert status == 201
    assert result["token"] == "app-generated-token"
    api_token = session.add.call_args.args[0]
    assert api_token.app_id == "app-1"
    assert api_token.tenant_id == "tenant-1"
    assert api_token.type == ApiTokenType.APP
    generate_api_key.assert_called_once_with("app-", 24, session=session)
    session.execute.assert_called_once()
    session.scalar.assert_called_once()
    session.commit.assert_called_once()


def test_delete_api_key_rejects_non_admin_account() -> None:
    resource = _make_key_resource()
    raw_delete = cast(
        Callable[[BaseApiKeyResource, object, str, str, str, Account], tuple[str, int]],
        inspect.unwrap(BaseApiKeyResource.delete),
    )
    session = MagicMock()
    session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()

    with pytest.raises(Forbidden):
        raw_delete(
            resource,
            session,
            "app-1",
            "key-1",
            "tenant-1",
            _make_account(TenantAccountRole.NORMAL),
        )

    session.execute.assert_called_once()
    session.scalar.assert_not_called()


def test_delete_api_key_uses_injected_session_user_and_tenant() -> None:
    resource = _make_key_resource()
    raw_delete = cast(
        Callable[[BaseApiKeyResource, object, str, str, str, Account], tuple[str, int]],
        inspect.unwrap(BaseApiKeyResource.delete),
    )
    api_key = SimpleNamespace(token="app-token", type=ApiTokenType.APP)
    session = MagicMock()
    session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
    session.scalar.return_value = api_key

    with patch("controllers.console.apikey.ApiTokenCache.delete") as delete_cache:
        result, status = raw_delete(
            resource,
            session,
            "app-1",
            "key-1",
            "tenant-1",
            _make_account(TenantAccountRole.OWNER),
        )

    delete_cache.assert_called_once_with("app-token", ApiTokenType.APP)
    assert session.execute.call_count == 2
    session.scalar.assert_called_once()
    session.commit.assert_called_once()
    assert result == ""
    assert status == 204


# ─────── v3 (app-remote-login-binding): olb- 类型创建 / mask / per-type 上限 ───────


class TestApiKeyCreatePayload:
    def test_empty_payload_defaults_to_app_type(self) -> None:
        """兼容旧 UI:老 POST 不带 body → type='app', name=None。"""
        payload = ApiKeyCreatePayload.model_validate({})
        assert payload.type == "app"
        assert payload.name is None

    def test_olb_type_explicit(self) -> None:
        payload = ApiKeyCreatePayload.model_validate({"type": "offline_login_binding", "name": "prod-cookie-fetch"})
        assert payload.type == "offline_login_binding"
        assert payload.name == "prod-cookie-fetch"

    def test_unknown_fields_rejected(self) -> None:
        with pytest.raises(ValidationError):
            ApiKeyCreatePayload.model_validate({"type": "app", "extra": "x"})

    def test_empty_name_rejected(self) -> None:
        """name 一旦被显式提供则 ``min_length=1`` 生效;``None`` 与 ``""`` 不同。"""
        with pytest.raises(ValidationError):
            ApiKeyCreatePayload.model_validate({"type": "app", "name": ""})


class TestMaskOlbToken:
    def test_olb_token_masked(self) -> None:
        """决策 1: olb- 前缀一次性显示,GET 仅返回 ``olb-****XXXX``。"""
        assert _mask_olb_token("olb-AbCdEfGh1234", "offline_login_binding") == "olb-****1234"

    def test_app_token_not_masked(self) -> None:
        assert _mask_olb_token("app-PlainToken99", "app") == "app-PlainToken99"

    def test_olb_type_without_olb_prefix_not_fabricated(self) -> None:
        """生成器保证 olb- 前缀;非 olb- 形态不虚构成已 mask 的样子。"""
        assert _mask_olb_token("legacy-token", "offline_login_binding") == "legacy-token"

    def test_dataset_token_not_masked(self) -> None:
        assert _mask_olb_token("ds-XYZ999abcd", "dataset") == "ds-XYZ999abcd"


class TestAppApiKeyListOlbBehavior:
    """App 侧 GET / POST 对 olb- 类型的 v3 行为."""

    def test_get_masks_only_olb_keys(self) -> None:
        resource = AppApiKeyListResource()
        app_key = SimpleNamespace(
            id="k1",
            type=ApiTokenType.APP,
            token="app-PlainToken99",
            name=None,
            last_used_at=None,
            created_at=None,
        )
        olb_key = SimpleNamespace(
            id="k2",
            type=ApiTokenType.OFFLINE_LOGIN_BINDING,
            token="olb-AbCdEfGh1234",
            name="key-1",
            last_used_at=None,
            created_at=None,
        )
        session = MagicMock()
        session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
        session.scalars.return_value.all.return_value = [app_key, olb_key]

        result = resource._get_api_key_list("app-1", "tenant-1", session=session)

        app_item = next(i for i in result.data if i.type == "app")
        olb_item = next(i for i in result.data if i.type == "offline_login_binding")
        assert app_item.token == "app-PlainToken99"
        assert olb_item.token == "olb-****1234"
        assert olb_item.name == "key-1"

    def test_post_olb_uses_olb_prefix_and_created_by(self) -> None:
        """决策 11: created_by 总落;决策 1: olb- 前缀;决策 10: name 缺省时自动 key-{N}。"""
        resource = AppApiKeyListResource()
        session = MagicMock()
        session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
        session.scalar.return_value = 0  # 现存 olb- = 0

        with (
            patch("controllers.console.apikey.ApiToken.generate_api_key", return_value="olb-generated") as gen,
            patch(
                "controllers.console.apikey.current_account_with_tenant",
                return_value=(SimpleNamespace(id="user-1"), "tenant-1"),
            ),
        ):
            api_token = resource._create_api_key_typed(
                "app-1",
                "tenant-1",
                payload=ApiKeyCreatePayload.model_validate({"type": "offline_login_binding"}),
                session=session,
            )

        gen.assert_called_once_with("olb-", 24, session=session)
        assert api_token.type == ApiTokenType.OFFLINE_LOGIN_BINDING
        assert api_token.token == "olb-generated"
        assert api_token.created_by == "user-1"
        assert api_token.name == "key-1"  # 决策 10: 现存 0 → key-1

    def test_post_olb_auto_increments_default_name(self) -> None:
        """决策 10: 第二把缺省名 ``key-2``(N = 现存 olb- 数量 + 1)。"""
        resource = AppApiKeyListResource()
        session = MagicMock()
        session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
        session.scalar.return_value = 1  # 现存 olb- = 1

        with (
            patch("controllers.console.apikey.ApiToken.generate_api_key", return_value="olb-generated"),
            patch(
                "controllers.console.apikey.current_account_with_tenant",
                return_value=(SimpleNamespace(id="user-1"), "tenant-1"),
            ),
        ):
            api_token = resource._create_api_key_typed(
                "app-1",
                "tenant-1",
                payload=ApiKeyCreatePayload.model_validate({"type": "offline_login_binding"}),
                session=session,
            )
        assert api_token.name == "key-2"

    def test_post_olb_respects_caller_name_when_given(self) -> None:
        """PRD US-1: name 可选;显式给出时优先保留调用者意图。"""
        resource = AppApiKeyListResource()
        session = MagicMock()
        session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
        session.scalar.return_value = 0

        with (
            patch("controllers.console.apikey.ApiToken.generate_api_key", return_value="olb-generated"),
            patch(
                "controllers.console.apikey.current_account_with_tenant",
                return_value=(SimpleNamespace(id="user-1"), "tenant-1"),
            ),
        ):
            api_token = resource._create_api_key_typed(
                "app-1",
                "tenant-1",
                payload=ApiKeyCreatePayload.model_validate(
                    {"type": "offline_login_binding", "name": "prod-cookie-fetch"}
                ),
                session=session,
            )
        assert api_token.name == "prod-cookie-fetch"

    def test_olb_per_type_cap_two(self) -> None:
        """决策 10: olb- 上限 2,app- 上限 10 per-type 独立计数。

        ``flask_restx.abort`` 在没有 HTTP request context 时也能抛 BadRequest ——
        仅依赖 ``werkzeug.exceptions`` 的纯异常语义。
        """
        resource = AppApiKeyListResource()
        session = MagicMock()
        session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
        session.scalar.return_value = 2  # 现存 olb- = 2,触顶

        with pytest.raises(BadRequest):
            resource._create_api_key_typed(
                "app-1",
                "tenant-1",
                payload=ApiKeyCreatePayload.model_validate({"type": "offline_login_binding"}),
                session=session,
            )

    def test_app_creation_unaffected_by_olb_count(self) -> None:
        """per-type 计数:app- 侧 0 把 / olb- 侧 2 把,颁发 app- 时不受 olb- 计数影响。"""
        resource = AppApiKeyListResource()
        session = MagicMock()
        session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()
        session.scalar.return_value = 0  # type='app' 计数是 0(查询按 type 过滤)

        with (
            patch("controllers.console.apikey.ApiToken.generate_api_key", return_value="app-generated"),
            patch(
                "controllers.console.apikey.current_account_with_tenant",
                return_value=(SimpleNamespace(id="user-1"), "tenant-1"),
            ),
        ):
            api_token = resource._create_api_key_typed(
                "app-1",
                "tenant-1",
                payload=ApiKeyCreatePayload.model_validate({}),
                session=session,
            )
        assert api_token.type == ApiTokenType.APP
        assert api_token.token == "app-generated"

    def test_post_rejects_dataset_type(self) -> None:
        """决策 1: dataset key 走独立资源,App 端点不伪接。"""
        resource = AppApiKeyListResource()
        session = MagicMock()
        session.execute.return_value.scalar_one_or_none.return_value = SimpleNamespace()

        with pytest.raises(BadRequest):
            resource._create_api_key_typed(
                "app-1",
                "tenant-1",
                payload=ApiKeyCreatePayload.model_validate({"type": "dataset"}),
                session=session,
            )
