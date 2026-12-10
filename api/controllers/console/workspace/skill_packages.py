"""工作空间 Skill 包库 Console API（阶段 2）。

前缀：``/console/api/workspaces/current/skill-packages``。
「我的 Skill」：``GET ?source_type=upload&unbound_for_agent={agent_id}``。
"""

from __future__ import annotations

from uuid import UUID

from flask import request
from flask_restx import Resource

from controllers.console import console_ns
from controllers.console.wraps import (
    account_initialization_required,
    edit_permission_required,
    setup_required,
    with_current_user,
)
from core.db.session_factory import session_factory
from core.skill_package.service import SkillPackageService
from libs.login import login_required
from models import Account


@console_ns.route("/workspaces/current/skill-packages")
class WorkspaceSkillPackagesApi(Resource):
    @console_ns.doc("list_workspace_skill_packages")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account):
        source_type = (request.args.get("source_type") or "").strip() or None
        unbound_for_agent = (request.args.get("unbound_for_agent") or "").strip() or None
        with session_factory.create_session() as session:
            data = SkillPackageService(session).list_packages(
                tenant_id=current_user.current_tenant_id,
                source_type=source_type,
                unbound_for_agent=unbound_for_agent,
            )
        return {"data": data}, 200


@console_ns.route("/workspaces/current/skill-packages/versions/<uuid:package_version_id>")
class WorkspaceSkillPackageVersionApi(Resource):
    @console_ns.doc("get_workspace_skill_package_version")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, package_version_id: UUID):
        with session_factory.create_session() as session:
            data = SkillPackageService(session).get_package(
                tenant_id=current_user.current_tenant_id,
                package_version_id=str(package_version_id),
            )
        return data, 200

    @console_ns.doc("delete_workspace_skill_package_version")
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    def delete(self, current_user: Account, package_version_id: UUID):
        with session_factory.create_session() as session:
            SkillPackageService(session).delete_upload_package(
                tenant_id=current_user.current_tenant_id,
                package_version_id=str(package_version_id),
            )
        return "", 204
