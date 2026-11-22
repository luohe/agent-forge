"""插件目录错误码（对齐接口契约 §6）。

用 BaseHTTPException 携带稳定 error_code + HTTP 状态；Flask-RESTful 错误处理器
会序列化成 ``{code, message, status}`` 响应体。
"""

from libs.exception import BaseHTTPException


class PluginCatalogInvalidPkgError(BaseHTTPException):
    error_code = "plugin_catalog_invalid_pkg"
    description = "Invalid .difypkg"
    code = 422


class PluginCatalogInvalidCategoryError(BaseHTTPException):
    error_code = "plugin_catalog_invalid_category"
    description = "Invalid category; must be tool or trigger"
    code = 422


class PluginCatalogTypeUnsupportedError(BaseHTTPException):
    error_code = "plugin_catalog_type_unsupported"
    description = "Plugin type must be tool or trigger"
    code = 422


class PluginCatalogOrgNameConflictError(BaseHTTPException):
    error_code = "plugin_catalog_org_name_conflict"
    description = "org/name is already taken by another uploader"
    code = 409


class PluginCatalogVersionExistsError(BaseHTTPException):
    error_code = "plugin_catalog_version_exists"
    description = "该版本已存在，不能覆盖"
    code = 409


class PluginCatalogVersionFrozenError(BaseHTTPException):
    error_code = "plugin_catalog_version_frozen"
    description = "版本已固化，不能删除或修改"
    code = 422


class PluginCatalogNotUnlistedError(BaseHTTPException):
    error_code = "plugin_catalog_not_unlisted"
    description = "Only unlisted entries can be deleted"
    code = 422


class PluginCatalogNotListedError(BaseHTTPException):
    error_code = "plugin_catalog_not_listed"
    description = "Only listed entries can be installed"
    code = 422


class PluginCatalogNotFoundError(BaseHTTPException):
    error_code = "plugin_catalog_not_found"
    description = "Plugin catalog entry not found"
    code = 404
