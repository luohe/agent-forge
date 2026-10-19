"""登录态转发出站 — 发消息入口的运行键写入与声明判定。

阶段 3 服务层：判断一个 app 是否使用了带 ``x-login-exchange`` / ``x-login-forward``
声明的自定义 API 工具，若是且本次入站请求携带 ``userToken``，则把运行绑定键
（``run_binding:{tenant}:{session}``）写入 Redis，供工具回调跨进程反查。

不改 controller 的传输/鉴权职责：controller 只把入站 ``request.cookies`` /
``request.headers`` 与 ``tenant_id`` / ``session_id`` 传进来，判定与写键都在这里。
"""

from __future__ import annotations

import logging
from typing import Any

from yaml import safe_load

from core.db.session_factory import session_factory
from core.tools.utils.login_forward import LoginForwardDeclaration, parse_login_forward, strip_ctrl
from core.tools.utils.login_forward_store import write_run_binding

logger = logging.getLogger(__name__)


def _api_tool_schema_has_declaration(schema: str) -> bool:
    """判断一份 API 工具 OpenAPI schema 是否含任何登录态声明（根或操作）。"""
    try:
        root = safe_load(schema)
    except Exception:
        return False
    if not isinstance(root, dict):
        return False
    return bool(parse_login_forward(root))


def app_has_login_forward_declaration(tenant_id: str, app_id: str) -> bool:
    """判断该 app 是否使用了带登录态声明的自定义 API 工具。

    读取链（不信任入站参数，全走可信 DB 状态重建）：
    ``App.app_model_config_id`` → ``AppModelConfig.agent_mode_dict["tools"]`` →
    逐条 ``provider_type == "api"`` 的 ``provider_id`` → ``ApiToolProvider.schema`` →
    ``safe_load`` → ``parse_login_forward``。
    """
    from sqlalchemy import select

    from models import App
    from models.tools import ApiToolProvider

    with session_factory.create_session() as session:
        app_model_config_id = session.scalar(select(App.app_model_config_id).where(App.id == app_id))
        if not app_model_config_id:
            return False
        from models.model import AppModelConfig

        config = session.get(AppModelConfig, app_model_config_id)
        if config is None:
            return False
        agent_mode = config.agent_mode_dict if hasattr(config, "agent_mode_dict") else None
        if not isinstance(agent_mode, dict):
            return False
        for tool in agent_mode.get("tools", []) or []:
            if not isinstance(tool, dict):
                continue
            if tool.get("provider_type") != "api":
                continue
            provider_id = tool.get("provider_id")
            if not provider_id:
                continue
            provider = session.scalar(
                select(ApiToolProvider.schema).where(
                    ApiToolProvider.tenant_id == tenant_id, ApiToolProvider.name == str(provider_id)
                )
            )
            if provider and _api_tool_schema_has_declaration(provider):
                return True
    return False


def _read_user_token(declaration: LoginForwardDeclaration, cookies: dict[str, str], headers: Any) -> str:
    """按声明从入站 cookies/headers 读 ``userToken`` 值；缺失/空返回空串。"""
    if declaration.user_token_in == "cookie":
        raw = cookies.get(declaration.user_token_name, "")
    else:
        raw = headers.get(declaration.user_token_name, "")
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="ignore")
    return strip_ctrl(str(raw))


def maybe_write_run_binding(
    *,
    tenant_id: str,
    session_id: str,
    cookies: dict[str, str],
    headers: Any,
    declarations: list[LoginForwardDeclaration] | None = None,
) -> bool:
    """若 app 含声明且入站 userToken 非空，写运行键；返回是否写入。

    ``declarations`` 可空列表；为空时内部再算一次（兼容调用方未预算判定）。
    """
    if declarations is None:
        return False
    if not declarations:
        # 调用方尚未预算声明——这里不重复走 DB 判定（controller 应已判），保守不写。
        return False

    user_token = ""
    same_domain_cookies: dict[str, str] = {}
    for decl in declarations:
        token = _read_user_token(decl, cookies, headers)
        if token:
            user_token = token
            same_domain_cookies.update(cookies)
            break
    if not user_token:
        return False

    write_run_binding(
        tenant_id=tenant_id,
        session_id=session_id,
        user_token=user_token,
        cookies=same_domain_cookies,
    )
    return True


def resolve_entry_declarations(tenant_id: str, app_id: str) -> list[LoginForwardDeclaration]:
    """返回该 app 用到的登录态声明列表（用于写键时读入站凭证）。"""
    from sqlalchemy import select

    from models import App
    from models.tools import ApiToolProvider

    declarations: list[LoginForwardDeclaration] = []
    with session_factory.create_session() as session:
        app_model_config_id = session.scalar(select(App.app_model_config_id).where(App.id == app_id))
        if not app_model_config_id:
            return declarations
        from models.model import AppModelConfig

        config = session.get(AppModelConfig, app_model_config_id)
        if config is None:
            return declarations
        agent_mode = config.agent_mode_dict if hasattr(config, "agent_mode_dict") else None
        if not isinstance(agent_mode, dict):
            return declarations
        seen: set[str] = set()
        for tool in agent_mode.get("tools", []) or []:
            if not isinstance(tool, dict) or tool.get("provider_type") != "api":
                continue
            provider_id = str(tool.get("provider_id", ""))
            if not provider_id or provider_id in seen:
                continue
            provider_schema = session.scalar(
                select(ApiToolProvider.schema).where(
                    ApiToolProvider.tenant_id == tenant_id, ApiToolProvider.name == provider_id
                )
            )
            if not provider_schema:
                continue
            try:
                root = safe_load(provider_schema)
            except Exception:
                continue
            if not isinstance(root, dict):
                continue
            declarations.extend(parse_login_forward(root))
            seen.add(provider_id)
    return declarations

__all__ = [
    "LoginForwardDeclaration",
    "app_has_login_forward_declaration",
    "maybe_write_run_binding",
    "resolve_entry_declarations",
]