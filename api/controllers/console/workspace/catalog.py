"""插件目录 console controller（决策 13：独立文件，不塞进 plugin.py）。

路由挂 ``/workspaces/current/plugin/catalog/...``，鉴权：
- 账号级管理动作（decode / upload / my / unlist / relist / delete / detail）：只 ``login_required``。
- 安装（install）：``login_required + PLUGIN_INSTALL``（与本地安装一致，不新加门禁）。
"""

import io
from typing import Any

from flask import request, send_file
from flask_restx import Resource

from configs import dify_config
from controllers.console import console_ns
from controllers.console.workspace import plugin_permission_required
from controllers.console.wraps import (
    RBACPermission,
    RBACResourceScope,
    account_initialization_required,
    rbac_permission_required,
    setup_required,
    with_current_tenant_id,
    with_current_user_id,
)
from core.plugin.catalog.errors import PluginCatalogInvalidCategoryError, PluginCatalogInvalidPkgError
from core.plugin.catalog.service import PluginCatalogService
from core.plugin.impl.exc import PluginDaemonClientSideError
from extensions.ext_database import db
from graphon.model_runtime.utils.encoders import jsonable_encoder
from libs.login import login_required
from models.plugin_catalog import PluginCatalogCategory


def _read_pkg() -> bytes:
    file = request.files.get("pkg")
    if file is None:
        raise PluginCatalogInvalidPkgError()
    content = file.stream.read()
    if len(content) > dify_config.PLUGIN_MAX_PACKAGE_SIZE:
        raise PluginCatalogInvalidPkgError()
    return content


def _icon_path(entry) -> str:
    """卡片 icon。字节在 storage（plugin-catalog/{id}.icon），不是工作空间里的已安装插件资源。"""
    return f"/plugin-catalog/{entry.id}/icon"


def _entry_dict(entry) -> dict[str, Any]:
    """列表字段（接口契约 §3），不含 capabilities / manifest 全量。"""
    return {
        "id": entry.id,
        "org": entry.org,
        "name": entry.name,
        "version": entry.version,
        "category": entry.category.value,
        "label": entry.label,
        "description": entry.description,
        "icon": _icon_path(entry),
        "tags": entry.tags,
        "memory": entry.memory,
        "permissions": entry.permissions,
        "domains": entry.domains,
        "status": entry.status.value,
        "uploader_id": entry.uploader_id,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
        "updated_at": entry.updated_at.isoformat() if entry.updated_at else None,
    }


def _version_ref(entry) -> dict[str, Any]:
    return {
        "id": entry.id,
        "version": entry.version,
        "status": entry.status.value,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
    }


def _detail_dict(entry, readme: str | None, versions: list) -> dict[str, Any]:
    data = _entry_dict(entry)
    data["capabilities"] = entry.capabilities
    data["readme"] = readme
    data["versions"] = [_version_ref(item) for item in versions]
    manifest = entry.manifest or {}
    data["author"] = manifest.get("author") or entry.org
    data["minimum_dify_version"] = (manifest.get("meta") or {}).get("minimum_dify_version")
    return data


def _parse_page_limit() -> tuple[int, int]:
    page = int(request.args.get("page", 1))
    limit = int(request.args.get("limit", 20))
    return max(page, 1), max(min(limit, 100), 1)


def _parse_category(required: bool) -> PluginCatalogCategory | None:
    raw = request.args.get("category")
    if not raw:
        if required:
            raise PluginCatalogInvalidCategoryError()
        return None
    try:
        return PluginCatalogCategory(raw)
    except ValueError:
        raise PluginCatalogInvalidCategoryError()


def _page_envelope(items, total: int, page: int, limit: int) -> dict[str, Any]:
    return {
        "data": [_entry_dict(item) for item in items],
        "page": page,
        "limit": limit,
        "total": total,
        "has_more": page * limit < total,
    }


def _icon_mimetype(data: bytes) -> str:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    stripped = data.lstrip()
    if stripped.startswith((b"<svg", b"<?xml", b"<")):
        return "image/svg+xml"
    return "application/octet-stream"


@console_ns.route("/workspaces/current/plugin/catalog/decode")
class PluginCatalogDecodeApi(Resource):
    @console_ns.doc(consumes=["multipart/form-data"])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    def post(self, tenant_id: str):
        pkg = _read_pkg()
        try:
            return PluginCatalogService(db).decode(tenant_id, pkg), 201
        except PluginDaemonClientSideError as e:
            return {"code": "plugin_error", "message": e.description}, 400


@console_ns.route("/workspaces/current/plugin/catalog/upload")
class PluginCatalogUploadApi(Resource):
    @console_ns.doc(consumes=["multipart/form-data"])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user_id
    @with_current_tenant_id
    def post(self, tenant_id: str, user_id: str):
        pkg = _read_pkg()
        try:
            entry = PluginCatalogService(db).upload(tenant_id, user_id, pkg)
        except PluginDaemonClientSideError as e:
            return {"code": "plugin_error", "message": e.description}, 400
        return _entry_dict(entry), 201


@console_ns.route("/workspaces/current/plugin/catalog/my")
class PluginCatalogMyApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user_id
    @with_current_tenant_id
    def get(self, tenant_id: str, user_id: str):
        page, limit = _parse_page_limit()
        category = _parse_category(required=False)
        service = PluginCatalogService(db)
        items, total = service.my_entries(user_id, category, page, limit)
        envelope = _page_envelope(items, total, page, limit)
        envelope["summary"] = service.my_summary(user_id)
        return envelope


@console_ns.route("/workspaces/current/plugin/catalog/versions")
class PluginCatalogVersionsApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    def get(self, tenant_id: str):
        org = (request.args.get("org") or "").strip()
        name = (request.args.get("name") or "").strip()
        if not org or not name:
            return {"versions": []}
        versions = PluginCatalogService(db).list_versions(org, name)
        return {"versions": [_version_ref(item) for item in versions]}


@console_ns.route("/workspaces/current/plugin/catalog/list")
class PluginCatalogListApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    def get(self, tenant_id: str):
        page, limit = _parse_page_limit()
        category = _parse_category(required=True)
        items, total = PluginCatalogService(db).list_entries(category, page, limit)
        return _page_envelope(items, total, page, limit)


@console_ns.route("/workspaces/current/plugin/catalog/<string:entry_id>/detail")
class PluginCatalogDetailApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user_id
    @with_current_tenant_id
    def get(self, tenant_id: str, user_id: str, entry_id: str):
        service = PluginCatalogService(db)
        entry = service.get_visible_entry(entry_id, user_id)
        readme = service.get_readme_text(entry_id)
        versions = service.list_versions(entry.org, entry.name, viewer_id=user_id)
        return _detail_dict(entry, readme, versions)


@console_ns.route("/workspaces/current/plugin/catalog/<string:entry_id>/unlist")
class PluginCatalogUnlistApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user_id
    @with_current_tenant_id
    def post(self, tenant_id: str, user_id: str, entry_id: str):
        entry = PluginCatalogService(db).unlist(user_id, entry_id)
        return _entry_dict(entry)


@console_ns.route("/workspaces/current/plugin/catalog/<string:entry_id>/relist")
class PluginCatalogRelistApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user_id
    @with_current_tenant_id
    def post(self, tenant_id: str, user_id: str, entry_id: str):
        entry = PluginCatalogService(db).relist(user_id, entry_id)
        return _entry_dict(entry)


@console_ns.route("/workspaces/current/plugin/catalog/<string:entry_id>")
class PluginCatalogDeleteApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_user_id
    @with_current_tenant_id
    def delete(self, tenant_id: str, user_id: str, entry_id: str):
        PluginCatalogService(db).delete(user_id, entry_id)
        return {"success": True}, 200


@console_ns.route("/workspaces/current/plugin/catalog/<string:entry_id>/switch")
class PluginCatalogSwitchApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @rbac_permission_required(RBACResourceScope.WORKSPACE, RBACPermission.PLUGIN_INSTALL, resource_required=False)
    @plugin_permission_required(install_required=True)
    @with_current_tenant_id
    def post(self, tenant_id: str, entry_id: str):
        body = request.get_json(silent=True) or {}
        original = body.get("original_plugin_unique_identifier")
        if not isinstance(original, str) or not original.strip():
            return {"code": "plugin_catalog_invalid_pkg", "message": "缺少当前安装标识"}, 422
        try:
            result = PluginCatalogService(db).switch_installed_version(tenant_id, entry_id, original.strip())
        except PluginDaemonClientSideError as e:
            return {"code": "plugin_error", "message": e.description}, 400
        return jsonable_encoder(result)


@console_ns.route("/workspaces/current/plugin/catalog/<string:entry_id>/install")
class PluginCatalogInstallApi(Resource):
    @setup_required
    @login_required
    @account_initialization_required
    @rbac_permission_required(RBACResourceScope.WORKSPACE, RBACPermission.PLUGIN_INSTALL, resource_required=False)
    @plugin_permission_required(install_required=True)
    @with_current_tenant_id
    def post(self, tenant_id: str, entry_id: str):
        try:
            result = PluginCatalogService(db).install_from_catalog(tenant_id, entry_id)
        except PluginDaemonClientSideError as e:
            return {"code": "plugin_error", "message": e.description}, 400
        return jsonable_encoder(result)


@console_ns.route("/plugin-catalog/<string:entry_id>/icon")
class PluginCatalogIconApi(Resource):
    """目录图标。从 storage 读字节，不经过工作空间，也不要登录（<img> 带不上鉴权头）。"""

    @setup_required
    def get(self, entry_id: str):
        data = PluginCatalogService(db).get_icon_bytes(entry_id)
        if data is None:
            return "", 404
        return send_file(
            io.BytesIO(data),
            mimetype=_icon_mimetype(data),
            max_age=dify_config.TOOL_ICON_CACHE_MAX_AGE,
        )
