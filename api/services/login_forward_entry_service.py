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


def _desired_api_provider_ids(agent: Any, session: Any, tenant_id: str, runtime_role: Any) -> list[str]:
    """返回该 agent 在指定运行时角色下配置的 API 工具 provider_id 列表。

    数据源与 preview/published 运行时一致：复用 ``load_desired_config``（Agent v2
    的 Draft/Snapshot 选择逻辑），从 ``config_dict["tools"]["dify_tools"]`` 里取
    ``provider_type == "api"`` 的项。provider_id 存的是 ``ApiToolProvider.id``
    （UUID），匹配键据此用 ``.id``。
    """
    from services.agent_runtime_resolver import load_desired_config

    desired = load_desired_config(session, tenant_id=tenant_id, agent=agent, runtime_role=runtime_role)
    if desired is None:
        return []
    tools = (desired.config_dict or {}).get("tools") or {}
    dify_tools = tools.get("dify_tools") or []
    ids: list[str] = []
    for tool in dify_tools:
        if not isinstance(tool, dict):
            continue
        if tool.get("provider_type") != "api":
            continue
        provider_id = tool.get("provider_id")
        if not provider_id:
            continue
        ids.append(str(provider_id))
    return ids


def _api_provider_declarations(session: Any, tenant_id: str, provider_ids: list[str]) -> list[LoginForwardDeclaration]:
    """按 provider_id（UUID）查 ``ApiToolProvider.schema`` 并解析登录态声明。"""
    from sqlalchemy import select

    from models.tools import ApiToolProvider

    declarations: list[LoginForwardDeclaration] = []
    seen: set[str] = set()
    for provider_id in provider_ids:
        if provider_id in seen:
            continue
        schema = session.scalar(
            select(ApiToolProvider.schema).where(
                ApiToolProvider.tenant_id == tenant_id, ApiToolProvider.id == provider_id
            )
        )
        if not schema:
            continue
        try:
            root = safe_load(schema)
        except Exception:
            continue
        if not isinstance(root, dict):
            continue
        declarations.extend(parse_login_forward(root))
        seen.add(provider_id)
    return declarations


def app_has_login_forward_declaration(tenant_id: str, agent: Any, runtime_role: Any) -> bool:
    """判断该 agent 在指定角色下是否使用了带登录态声明的自定义 API 工具。"""
    from core.agent_sdk.application.session_runtime.contracts import RuntimeRole as _RuntimeRole

    with session_factory.create_session() as session:
        provider_ids = _desired_api_provider_ids(
            agent, session, tenant_id, runtime_role or _RuntimeRole.PREVIEW
        )
        return bool(_api_provider_declarations(session, tenant_id, provider_ids))


def _read_user_token(declaration: LoginForwardDeclaration, cookies: dict[str, str], headers: Any) -> str:
    """按声明从入站 cookies/headers 读 ``userToken`` 值；缺失/空返回空串。"""
    if declaration.user_token_in == "cookie":
        raw = cookies.get(declaration.user_token_name, "")
    else:
        raw = headers.get(declaration.user_token_name, "")
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="ignore")
    return strip_ctrl(str(raw))


def _collect_forward_cookies(decl: LoginForwardDeclaration, inbound: dict[str, str]) -> dict[str, str]:
    """按声明的 ``forward`` 规则从入站 cookie 中挑出需要带到目标站的部分。

    - ``forward: all``：全量带入（当前为同源场景，不做禁带名单剥离，见需求池
      ``login-state-forward-outbound`` 的已知缺口记录）。
    - ``forward.cookies: [...]``：只带白名单内的（按 cookie 名小写匹配）。
    - 其他情况：空。
    所有名称与值统一走 :func:`strip_ctrl` 清洗，防 CR/LF 注入。
    """
    names = decl.forward_cookie_names
    if names is not None:
        # 名单模式：只保留声明过的
        return {
            strip_ctrl(str(name)): strip_ctrl(str(value))
            for name, value in inbound.items()
            if name.lower() in names
        }
    # all：全量带入（仍逐项 sanitize）
    return {strip_ctrl(str(name)): strip_ctrl(str(value)) for name, value in inbound.items()}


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
            same_domain_cookies.update(_collect_forward_cookies(decl, cookies))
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


def resolve_entry_declarations(tenant_id: str, agent: Any, runtime_role: Any) -> list[LoginForwardDeclaration]:
    """返回该 agent 在指定运行时角色下用到的登录态声明列表。

    数据源与 preview/published 运行时一致（复用 ``load_desired_config``），取
    ``dify_tools`` 中 ``provider_type == "api"`` 的工具，按 provider_id（UUID）
    匹配 ``ApiToolProvider.id``。
    """
    with session_factory.create_session() as session:
        provider_ids = _desired_api_provider_ids(agent, session, tenant_id, runtime_role)
        return _api_provider_declarations(session, tenant_id, provider_ids)


__all__ = [
    "LoginForwardDeclaration",
    "app_has_login_forward_declaration",
    "maybe_write_run_binding",
    "resolve_entry_declarations",
]