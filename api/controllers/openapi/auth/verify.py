from __future__ import annotations

from flask import request
from werkzeug.exceptions import Forbidden, NotFound, UnprocessableEntity

from configs import dify_config
from controllers.common.wraps import enforce_rbac_access
from controllers.openapi.auth.data import AuthData, CallerKind
from extensions.ext_database import db
from libs.oauth_bearer import Scope
from services.account_service import TenantService


def check_scope(data: AuthData) -> None:
    if data.required_scope is None:
        return
    if Scope.FULL in data.scopes or data.required_scope in data.scopes:
        return
    raise Forbidden("insufficient_scope")


def check_workspace_member(data: AuthData) -> None:
    """Assert the caller belongs to the resolved tenant.

    `load_workspace_role` stashes the membership role (None when the caller is
    not a member or is inactive). A missing membership surfaces as 404, not
    403, so workspace IDs don't leak across tenants.
    """
    if data.tenant_role is None:
        raise NotFound("workspace not found")


def check_workspace_mismatch(data: AuthData) -> None:
    if data.tenant is None:
        return
    request_workspace_id = data.path_params.get("workspace_id") or request.args.get("workspace_id")
    if request_workspace_id and request_workspace_id != str(data.tenant.id):
        raise UnprocessableEntity("workspace_id does not match app's workspace")


def check_workspace_role(data: AuthData) -> None:
    if dify_config.RBAC_ENABLED and data.rbac is not None:
        # fine-grained permission check is performed by RBAC
        return
    if data.allowed_roles is None:
        return
    if data.tenant_role is None:
        raise NotFound("workspace not found")
    if data.tenant_role not in data.allowed_roles:
        raise Forbidden("insufficient workspace role")


def check_rbac_permission(data: AuthData) -> None:
    req = data.rbac
    if req is None:
        return
    if not dify_config.RBAC_ENABLED:
        return
    # Only account callers are subject to RBAC; end_user access is scope-controlled.
    if data.caller_kind != CallerKind.ACCOUNT:
        return
    if data.account_id is None or data.tenant is None:
        raise Forbidden("rbac context missing")
    enforce_rbac_access(
        tenant_id=str(data.tenant.id),
        account_id=str(data.account_id),
        resource_type=req.resource_type,
        scene=req.scene,
        resource_required=req.resource_required,
        path_args=dict(data.path_params),
    )


def check_app_api_enabled(data: AuthData) -> None:
    if data.app is None:
        return
    if not data.app.enable_api:
        raise Forbidden("service_api_disabled")


def check_app_access(data: AuthData) -> None:
    if data.tenant is None:
        return
    if not TenantService.account_belongs_to_tenant(data.account_id, data.tenant.id, session=db.session()):
        raise Forbidden("subject_no_app_access")
