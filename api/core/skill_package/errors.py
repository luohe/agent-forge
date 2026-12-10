"""Skill 包库错误（稳定 error_code，对齐接口契约）。"""

from libs.exception import BaseHTTPException


class SkillPackageInvalidError(BaseHTTPException):
    error_code = "skill_package_invalid"
    description = "Invalid skill package ZIP or SKILL.md"
    code = 400


class SkillPackageMultiSkillError(BaseHTTPException):
    error_code = "skill_package_multi_skill"
    description = "ZIP contains more than one Skill"
    code = 400


class SkillPackageNotFoundError(BaseHTTPException):
    error_code = "skill_package_not_found"
    description = "Skill package version not found"
    code = 404


class SkillAgentNotFoundError(BaseHTTPException):
    error_code = "skill_agent_not_found"
    description = "Agent not found"
    code = 404


class SkillNameConflictError(BaseHTTPException):
    error_code = "skill_name_conflict"
    description = "Another skill with the same name is already installed on this agent"
    code = 400


class SkillInstallNameMismatchError(BaseHTTPException):
    error_code = "skill_install_name_mismatch"
    description = "Installed skill name must equal the package name"
    code = 400


class SkillBindFailedError(BaseHTTPException):
    error_code = "skill_bind_failed"
    description = "Failed to bind skill"
    code = 400


class SkillSyncFailedError(BaseHTTPException):
    error_code = "skill_sync_failed"
    description = "Failed to sync skill version"
    code = 400


class SkillNotBoundError(BaseHTTPException):
    error_code = "skill_not_bound"
    description = "Skill is not bound to this agent"
    code = 404


class SkillUnbindInUseError(BaseHTTPException):
    error_code = "skill_unbind_in_use"
    description = "Skill is still installed on this agent"
    code = 409


class SkillPackageInUseError(BaseHTTPException):
    error_code = "skill_package_in_use"
    description = "Skill package is still bound or installed"
    code = 409


class SkillPackageVersionExistsError(BaseHTTPException):
    error_code = "skill_package_version_exists"
    description = "This skill version already exists; bump version to update"
    code = 409
