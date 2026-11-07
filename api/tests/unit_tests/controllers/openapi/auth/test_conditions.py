from unittest.mock import patch

from controllers.openapi.auth.conditions import (
    EDITION_CE,
    EDITION_EE,
    EDITION_SAAS,
    HAS_ALLOWED_ROLES,
    HAS_RBAC,
    PATH_HAS_APP_ID,
    TOKEN_IS_OAUTH_ACCOUNT,
    TOKEN_IS_OAUTH_EXTERNAL_SSO,
    WORKSPACE_MEMBERSHIP_REQUIRED,
    Cond,
    config_cond,
    request_cond,
)
from controllers.openapi.auth.data import AuthData, Edition, RBACRequirement, RequestContext
from core.rbac import RBACPermission, RBACResourceScope
from libs.oauth_bearer import TokenType
from models.account import TenantAccountRole


def _ctx(token_type=TokenType.OAUTH_ACCOUNT, path_params=None, **kwargs):
    return RequestContext(
        token_type=token_type,
        path_params=path_params or {},
        **kwargs,
    )


def _data(**kwargs):
    defaults: dict = {"token_type": TokenType.OAUTH_ACCOUNT, "token_hash": "x", "scopes": frozenset()}
    defaults.update(kwargs)
    return AuthData(**defaults)


def test_and_both_true():
    a = Cond(lambda ctx, _: True)
    b = Cond(lambda ctx, _: True)
    assert (a & b)(_ctx()) is True


def test_and_one_false():
    a = Cond(lambda ctx, _: True)
    b = Cond(lambda ctx, _: False)
    assert (a & b)(_ctx()) is False


def test_or_one_true():
    a = Cond(lambda ctx, _: False)
    b = Cond(lambda ctx, _: True)
    assert (a | b)(_ctx()) is True


def test_or_both_false():
    a = Cond(lambda ctx, _: False)
    b = Cond(lambda ctx, _: False)
    assert (a | b)(_ctx()) is False


def test_invert():
    a = Cond(lambda ctx, _: True)
    assert (~a)(_ctx()) is False


def test_chain_and_or():
    always_true = Cond(lambda ctx, _: True)
    always_false = Cond(lambda ctx, _: False)
    assert ((always_true | always_false) & always_true)(_ctx()) is True


def test_request_cond_ignores_data():
    c = request_cond(lambda ctx: ctx.token_type == TokenType.OAUTH_ACCOUNT)
    assert c(_ctx(TokenType.OAUTH_ACCOUNT)) is True
    assert c(_ctx(TokenType.OAUTH_EXTERNAL_SSO)) is False


def test_config_cond_ignores_ctx_and_data():
    c = config_cond(lambda: True)
    assert c(_ctx()) is True
    c2 = config_cond(lambda: False)
    assert c2(_ctx(), _data()) is False


def test_token_is_oauth_account():
    assert TOKEN_IS_OAUTH_ACCOUNT(_ctx(TokenType.OAUTH_ACCOUNT)) is True
    assert TOKEN_IS_OAUTH_ACCOUNT(_ctx(TokenType.OAUTH_EXTERNAL_SSO)) is False


def test_token_is_oauth_external_sso():
    assert TOKEN_IS_OAUTH_EXTERNAL_SSO(_ctx(TokenType.OAUTH_EXTERNAL_SSO)) is True


def test_path_has_app_id_true():
    assert PATH_HAS_APP_ID(_ctx(path_params={"app_id": "abc"})) is True


def test_path_has_app_id_false():
    assert PATH_HAS_APP_ID(_ctx(path_params={})) is False


def test_edition_ce():
    with patch("controllers.openapi.auth.conditions.current_edition", return_value=Edition.CE):
        assert EDITION_CE(_ctx()) is True
        assert EDITION_EE(_ctx()) is False
        assert EDITION_SAAS(_ctx()) is False


def test_edition_ee():
    with patch("controllers.openapi.auth.conditions.current_edition", return_value=Edition.EE):
        assert EDITION_EE(_ctx()) is True
        assert EDITION_CE(_ctx()) is False


def test_edition_saas():
    with patch("controllers.openapi.auth.conditions.current_edition", return_value=Edition.SAAS):
        assert EDITION_SAAS(_ctx()) is True


def _rbac_req():
    return RBACRequirement(resource_type=RBACResourceScope.APP, scene=RBACPermission.APP_TEST_AND_RUN)


def test_has_rbac_true():
    assert HAS_RBAC(_ctx(rbac=_rbac_req())) is True


def test_has_rbac_false():
    assert HAS_RBAC(_ctx(rbac=None)) is False


def test_has_rbac_default():
    assert HAS_RBAC(_ctx()) is False


def test_workspace_membership_required_true():
    assert WORKSPACE_MEMBERSHIP_REQUIRED(_ctx(workspace_membership=True)) is True


def test_workspace_membership_required_false():
    assert WORKSPACE_MEMBERSHIP_REQUIRED(_ctx(workspace_membership=False)) is False


def test_workspace_membership_required_default():
    assert WORKSPACE_MEMBERSHIP_REQUIRED(_ctx()) is False


def test_has_allowed_roles_true():
    ctx = _ctx(allowed_roles=frozenset({TenantAccountRole.OWNER}))
    assert HAS_ALLOWED_ROLES(ctx) is True


def test_has_allowed_roles_false():
    assert HAS_ALLOWED_ROLES(_ctx(allowed_roles=None)) is False


def test_has_allowed_roles_default():
    assert HAS_ALLOWED_ROLES(_ctx()) is False
