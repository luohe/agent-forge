"""Agent Skill 绑定 Console API（阶段 2）。

前缀：``/console/api/agent/<agent_id>/skill-bindings``。
安装写草稿不走本模块（composer）。
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

from flask import request
from flask_restx import Resource

from configs import dify_config
from controllers.console import console_ns
from controllers.console.wraps import (
    account_initialization_required,
    edit_permission_required,
    setup_required,
    with_current_user,
)
from core.db.session_factory import session_factory
from core.skill_package.errors import SkillPackageInvalidError
from core.skill_package.service import SkillPackageService
from libs.login import login_required
from models import Account


def _read_zip_file() -> bytes | None:
    file = request.files.get("file")
    if file is None:
        return None
    content = file.stream.read()
    if not content:
        return None
    if len(content) > dify_config.PLUGIN_MAX_PACKAGE_SIZE:
        raise SkillPackageInvalidError("ZIP exceeds size limit")
    return content


def _parse_json_field(name: str) -> Any:
    raw = request.form.get(name)
    if raw is None or raw == "":
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SkillPackageInvalidError(f"Invalid JSON in form field '{name}'") from exc


def _bind_payload() -> dict[str, Any]:
    payload = _parse_json_field("payload")
    if isinstance(payload, dict):
        data = dict(payload)
    else:
        data = {}

    for key in ("source_type", "source_ref", "title", "author", "description"):
        if key not in data and request.form.get(key) is not None:
            data[key] = request.form.get(key)

    if "remote_versions" not in data:
        remote = _parse_json_field("remote_versions")
        if remote is None and request.form.get("remote_versions"):
            # Allow comma-separated fallback.
            remote = [part.strip() for part in (request.form.get("remote_versions") or "").split(",") if part.strip()]
        if remote is not None:
            data["remote_versions"] = remote

    return data


def _sync_payload() -> dict[str, Any]:
    payload = _parse_json_field("payload")
    if isinstance(payload, dict):
        data = dict(payload)
    else:
        data = {}
    if "source_version" not in data and request.form.get("source_version") is not None:
        data["source_version"] = request.form.get("source_version")
    if "skill_name" not in data and request.form.get("skill_name") is not None:
        data["skill_name"] = request.form.get("skill_name")
    return data


@console_ns.route("/agent/<uuid:agent_id>/skill-bindings")
class AgentSkillBindingsApi(Resource):
    @console_ns.doc("list_agent_skill_bindings")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user
    def get(self, current_user: Account, agent_id: UUID):
        with session_factory.create_session() as session:
            data = SkillPackageService(session).list_bindings(
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
            )
        return {"data": data}, 200

    @console_ns.doc("bind_agent_skill")
    @console_ns.doc(consumes=["multipart/form-data"])
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        payload = _bind_payload()
        source_type = str(payload.get("source_type") or "").strip()
        source_ref = str(payload.get("source_ref") or "").strip()
        remote_versions = payload.get("remote_versions") or []
        if not isinstance(remote_versions, list):
            raise SkillPackageInvalidError("remote_versions must be a list")
        if not source_type or not source_ref:
            raise SkillPackageInvalidError("source_type and source_ref are required")

        zip_bytes = _read_zip_file()
        source_version = str(payload.get("source_version") or "").strip() or None
        skill_name = str(payload.get("skill_name") or "").strip() or None
        with session_factory.create_session() as session:
            binding = SkillPackageService(session).bind(
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
                account_id=current_user.id,
                source_type=source_type,
                source_ref=source_ref,
                remote_versions=[str(item) for item in remote_versions],
                zip_bytes=zip_bytes,
                source_version=source_version,
                skill_name=skill_name,
                title=payload.get("title"),
                author=payload.get("author"),
                description=payload.get("description"),
            )
        return binding, 201


@console_ns.route("/agent/<uuid:agent_id>/skill-bindings/upload")
class AgentSkillBindingUploadApi(Resource):
    @console_ns.doc("upload_agent_skill_binding")
    @console_ns.doc(consumes=["multipart/form-data"])
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID):
        zip_bytes = _read_zip_file()
        if not zip_bytes:
            raise SkillPackageInvalidError("ZIP file is required")
        with session_factory.create_session() as session:
            result = SkillPackageService(session).upload_and_bind(
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
                account_id=current_user.id,
                zip_bytes=zip_bytes,
                title=request.form.get("title"),
                author=request.form.get("author"),
                description=request.form.get("description"),
            )
        return result, 201


@console_ns.route("/agent/<uuid:agent_id>/skill-bindings/<string:source_type>/<string:source_ref>")
class AgentSkillBindingItemApi(Resource):
    @console_ns.doc("unbind_agent_skill")
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    def delete(self, current_user: Account, agent_id: UUID, source_type: str, source_ref: str):
        with session_factory.create_session() as session:
            SkillPackageService(session).unbind(
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
                source_type=source_type,
                source_ref=source_ref,
            )
        return "", 204


@console_ns.route("/agent/<uuid:agent_id>/skill-bindings/<string:source_type>/<string:source_ref>/sync")
class AgentSkillBindingSyncApi(Resource):
    @console_ns.doc("sync_agent_skill_binding")
    @console_ns.doc(consumes=["multipart/form-data"])
    @setup_required
    @login_required
    @account_initialization_required
    @edit_permission_required
    @with_current_user
    def post(self, current_user: Account, agent_id: UUID, source_type: str, source_ref: str):
        payload = _sync_payload()
        source_version = str(payload.get("source_version") or "").strip()
        zip_bytes = _read_zip_file()
        with session_factory.create_session() as session:
            package = SkillPackageService(session).sync(
                tenant_id=current_user.current_tenant_id,
                agent_id=str(agent_id),
                account_id=current_user.id,
                source_type=source_type,
                source_ref=source_ref,
                source_version=source_version,
                zip_bytes=zip_bytes,
                skill_name=str(payload.get("skill_name") or "").strip() or None,
            )
        return package, 200
