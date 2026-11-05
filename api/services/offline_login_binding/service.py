"""触发器登录态绑定 — 业务编排 Service(后端 TRD §3 / §4 / §5 / §8 / §9 / §10)。

职责:
- ``list_eligibility``: 拉该 trigger 所在 app 的全部 API 工具 schema, 解析 x-login-*
  声明, 域粒度去重, LEFT JOIN ``offline_login_bindings`` 生成授权资格行。读路径
  对 ``{active 且 effective<=now}`` 行仅在响应里把 status 改 ``expired``, 不回写 DB
  (读路径不写, 决策 6 + TRD §8 路径 C)。
- ``capture_forward`` / ``capture_exchange``: 双轨捕获 (决策 5.5, 旧单步创建路径保留)。
- ``preview_capture`` / ``confirm_capture``: 两步授权 (决策 4 UX 透明化 + 决策 8 短
  TTL 暂存, ``preview_token`` 一次性消费, Redis 5 min TTL, 见 §4.3.0)：
  - ``preview_capture``: 真实调一次 capture,把 items + declaration 写进
    ``trigger_login_capture_preview`` Redis 键,返回 ``preview_token`` + 真实 cookie
    自然寿命,前端据此时给用户占位警告。
  - ``confirm_capture``: 拿 ``preview_token`` 出 Redis items → ``_persist_binding``
    落 PG → 一次性销毁 token。
- ``_persist_binding``: 三层 min 算 ``effective_expires_at``, KEK 封套后落库 (决策 4 + 决策 8)。
- CRUD: list / get / revoke / delete_binding / recapture / preview_recapture / confirm_recapture。
  一期 PATCH 调整过期策略已下线 — 改 policy 走 recapture-preview → recapture-confirm 两步,
  等价于"重新授权"时同步更新 policy (讨论结论: cookie 还活着就换 policy
  场景与绑定替换心智一致,合并入口减少 UX 分叉)。

**日志安全约束 (决策 8 + TRD §5 "安全" 段)**:
本模块任何 ``logger.×`` 调用都不允许出现在 keyword arguments / f-string 位置的
``items`` / ``wrapped_capture`` / ``kek`` / ``user_token`` / ``cookie_value`` /
原始 cookie / header 敏感明文。仅允许结构化 metadata (tenant_id / trigger_id /
binding_id / capture_source / status / *_at epoch 秒)。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from configs import dify_config
from core.agent_sdk.application.session_runtime.contracts import RuntimeRole
from core.tools.errors import ToolInvokeError, ToolSSRFError
from core.tools.utils import trigger_login_capture_preview
from core.tools.utils.login_forward import LoginForwardContext, LoginForwardDeclaration, parse_login_forward
from core.tools.utils.login_forward_domain import registered_domain
from core.tools.utils.login_forward_lifecycle import perform_login_exchange
from core.tools.utils.offline_login_crypto import build_aad, derive_kek, seal_capture
from libs.datetime_utils import naive_utc_now
from models.account import Account
from models.agent import Agent
from models.model import App
from models.offline_login_binding import (
    CaptureSource,
    OfflineLoginBinding,
    OfflineLoginBindingScope,
    OfflineLoginBindingStatus,
    RevokedReason,
    UserExpiresPolicy,
)
from models.tools import ApiToolProvider
from models.trigger import AppTrigger
from services.agent_runtime_resolver import load_desired_config

logger = logging.getLogger(__name__)


# ─────── 自定义异常(由 controller 翻译到 HTTP)───────


class OfflineLoginBindingError(Exception):
    """基类。"""


class MissingCookieError(OfflineLoginBindingError):
    """forward 类型且当前请求头缺少指定 cookie (契约 §4.3 missing_cookie)。"""

    def __init__(self, cookie_name: str) -> None:
        super().__init__(f"missing cookie: {cookie_name}")
        self.cookie_name = cookie_name


class BindingNotFoundError(OfflineLoginBindingError):
    """binding 不存在 / 跨 tenant / 跨 trigger (资源隐藏语义 → controller 译 404)。"""


class BindingConflictError(OfflineLoginBindingError):
    """同一 (trigger, domain) 已有 active binding (契约 §4.3 409)。"""


class DeclarationNotFoundError(OfflineLoginBindingError):
    """该 trigger 关联工具集内未找到匹配的 x-login-* 声明。"""


class PreviewNotFoundError(OfflineLoginBindingError):
    """preview_token 已过期 / 不存在 / 销毁 — controller 译 400 invalid_input 资源隐藏。"""


# ─────── Pydantic 行/响应模型(契约 §4.2)───────


class EligibilityRow(BaseModel):
    """授权资格表行 (derived view, 非 ORM)。

    ``current_binding_status_view`` 是视图字段: 仅读路径把 ``{active 且 effective<=now}``
    视图为 ``expired``, 不修改 ORM 对象本身 (读路径不写, 决策 6 路径 C)。
    """

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    tool_id: str
    tool_title: str
    tool_index: int
    registered_domain: str
    declaration_type: Literal["forward", "exchange"]
    cookie_name: str | None
    cookie_natural_ttl_seconds: int | None = None
    cookie_natural_expires_at: int | None = None
    current_binding: OfflineLoginBinding | None
    current_binding_status_view: str | None = None


class _ProviderDeclarations(BaseModel):
    """内部: 一份被解析出 x-login-* 声明的 provider schema。"""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    provider_id: str
    tool_title: str
    tool_index: int
    root: dict[str, Any]
    declarations: list[LoginForwardDeclaration]


# ─────── 一键授权 (bulk_authorize) 结果模型 (app-bulk-login-binding TRD §5) ───────


@dataclass(frozen=True)
class BulkRowSuccess:
    """bulk 单行成功结果 (契约 §4.2 succeeded[]); ``effective_expires_at`` 为 epoch 秒。"""

    scope_type: OfflineLoginBindingScope
    scope_id: str
    tool_id: str
    tool_title: str
    registered_domain: str
    binding_id: str
    effective_expires_at: int


@dataclass(frozen=True)
class BulkRowFailure:
    """bulk 单行失败结果 (契约 §4.2 failed[]);reason_code 取值见 决策 3
    (missing_cookie / ssrf_blocked / target_rejected / target_unreachable / internal_error)。"""

    scope_type: OfflineLoginBindingScope
    scope_id: str
    tool_id: str
    tool_title: str
    registered_domain: str
    reason_code: str
    message: str


@dataclass(frozen=True)
class BulkAuthorizeResult:
    """bulk_authorize 聚合返回 (决策 3 best-effort: 行级成败各自聚合, 整体不因行失败出异常)。"""

    total_rows: int
    succeeded: list[BulkRowSuccess]
    failed: list[BulkRowFailure]
    duration_ms: int


@dataclass(frozen=True)
class _BulkRowInput:
    """内部: 一份待捕获行 (scope × eligibility 展开), 由 _list_eligibility_all_scopes 产出。"""

    scope_type: OfflineLoginBindingScope
    scope_id: str
    trigger: AppTrigger | None
    runtime_role: RuntimeRole | None
    tool_id: str
    tool_title: str
    registered_domain: str
    declaration_type: Literal["forward", "exchange"]
    cookie_name: str | None
    current_binding: OfflineLoginBinding | None


@dataclass(frozen=True)
class BulkAuthorizeItem:
    """controller → service 的行级授权请求项 (契约 §12.2, ADR 决策 8)。

    定位字段 (``scope_type / scope_id / tool_id / registered_domain /
    declaration_type``) 必须命中当前 eligibility 行 —— scope/tool/域归属不在
    payload 里二次信任,只与真实展开结果比对;``user_expires_policy /
    custom_days`` 是行级过期策略的**请求值**,捕获成功后按此持久化到该
    (scope, domain) 的 binding 行 (行级回源,与单行授权同语义)。

    传输解耦 (决策 7): 纯 dataclass,不引用 flask request;``scope_id`` 对
    ``service_api`` 恒等于 app_id、对 ``trigger`` 为 trigger_id。
    """

    scope_type: OfflineLoginBindingScope
    scope_id: str
    tool_id: str
    registered_domain: str
    declaration_type: Literal["forward", "exchange"]
    user_expires_policy: UserExpiresPolicy
    custom_days: int | None = None


class BulkItemsDuplicateError(OfflineLoginBindingError):
    """items 去重键 ``(scope_type, scope_id, tool_id, registered_domain)`` 重复
    — controller 翻译 400 ``invalid_param`` (契约 §12.2)。"""


class BulkItemNotEligibleError(OfflineLoginBindingError):
    """item 定位字段与当前 eligibility 行不匹配 (scope 非法 / 行缺席 /
    declaration_type 漂移) — controller 翻译 400 ``invalid_param`` (契约 §12.2)。"""


class BulkConfigError(OfflineLoginBindingError):
    """bulk 授权错误基类。"""


class BulkConfigInvalidPolicyError(BulkConfigError):
    """策略与 custom_days 不配套 — controller 翻 400 invalid_policy。"""


# policy × custom_days 联合校验的取值域 (与单行 confirm 同规则)。
_MAX_CUSTOM_DAYS = 90


def validate_policy_consistency(*, user_expires_policy: UserExpiresPolicy, custom_days: int | None) -> None:
    """``policy × custom_days`` 联合校验 (与单行 confirm 同规则)。

    被 ``OfflineLoginBindingService.bulk_authorize`` 的 items 前置校验复用;
    不配套抛 ``BulkConfigInvalidPolicyError`` (controller 翻 400 ``invalid_policy``)。
    """
    if user_expires_policy == UserExpiresPolicy.CUSTOM_DAYS:
        if custom_days is None or not (1 <= custom_days <= _MAX_CUSTOM_DAYS):
            raise BulkConfigInvalidPolicyError(
                f"custom_days must be in [1, {_MAX_CUSTOM_DAYS}] when policy=custom_days"
            )
    elif custom_days is not None:
        raise BulkConfigInvalidPolicyError("custom_days must be None unless policy=custom_days")


# ─────── 内部工具函数 ───────


def _extract_registered_domain(root: dict[str, Any]) -> str:
    """从 OpenAPI ``servers[0].url`` 提取 host 并算 PSL;失败返回空串。

    与 ``http_surface._attach_login_forward_context`` 取 ``servers[0]`` 的范式一致。
    """
    servers = root.get("servers") or []
    if not servers or not isinstance(servers[0], dict):
        return ""
    url = str(servers[0].get("url") or "")
    if not url:
        return ""
    host = urlparse(url).hostname or ""
    if not host:
        return ""
    return registered_domain(host)


def _try_jwt_exp(value: str) -> int | None:
    """尝试把 value 当 JWT 解析,取 ``exp`` 声明;非 JWT 或无 exp 返回 None。"""
    import base64
    import json

    parts = value.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = parts[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload.encode()))
        exp = data.get("exp")
        return int(exp) if isinstance(exp, (int, float)) and exp > 0 else None
    except Exception:
        return None


def _default_ttl_cap_seconds() -> int:
    """读平台 TTL 上限 (决策 4 三层 min 中的 cap_floor)。

    抽成独立函数便于测试 monkeypatch, 与 ``_persist_binding`` / ``recapture`` /
    ``confirm_recapture`` 共享同一来源。
    """
    return int(dify_config.TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS)


def _resolve_item_expires_at_from_value(
    *,
    value: str,
    default_ttl_seconds: int = 0,
    now: int,
) -> int:
    """forward 类型 ``item_expires_at`` 计算 (决策 2 + TRD §4.1)。

    优先级: JWT exp > default_ttl_seconds > 兜底 ``TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS``。
    (cookie 自带的 ``Expires`` / ``Max-Age`` 在 forward 场景由浏览器请求头剥离后已
    不可得, 所以这里只能依赖 JWT exp 或声明默认; 拿不到任一者时按平台 TTL 上限兜底,
    与 max_cap 已下线后 follow_cookie 唯一兜底语义对齐 — 决策 4 P5 修订。)
    """
    jwt_exp = _try_jwt_exp(value)
    if jwt_exp:
        return jwt_exp
    if default_ttl_seconds and default_ttl_seconds > 0:
        return now + default_ttl_seconds
    return now + _default_ttl_cap_seconds()


def _compute_effective_expires_at(
    *,
    item_expires_at: int,
    user_expires_policy: UserExpiresPolicy,
    custom_days: int | None,
    now: int,
    ttl_cap_seconds: int,
) -> int:
    """三层 min (决策 4): ``min(item, user_computed, now + TTL_CAP)``。"""
    user_computed: int | None
    if user_expires_policy == UserExpiresPolicy.FOLLOW_COOKIE:
        user_computed = None
    elif user_expires_policy == UserExpiresPolicy.CUSTOM_DAYS:
        if not custom_days or custom_days <= 0:
            user_computed = None  # 防御: CUSTOM_DAYS 缺 days 时退化成 follow_cookie
        else:
            user_computed = now + custom_days * 86400
    else:
        # 防御性 default: Pydantic schema 已把 policy 域收敛到
        # follow_cookie / custom_days, 这个分支正常请求下不会到达; max_cap 已下线 (P5)。
        raise ValueError(f"unknown user_expires_policy: {user_expires_policy}")
    cap_floor = now + ttl_cap_seconds
    candidates = [item_expires_at, cap_floor]
    if user_computed is not None:
        candidates.append(user_computed)
    return min(candidates)


def _dump_declaration(decl: LoginForwardDeclaration) -> dict[str, Any]:
    """把 ``LoginForwardDeclaration`` 转成可 JSON 化的 dict, 写进 Redis preview.

    Confirm 阶段不再回查 schema, 直接用这份 dump 走完领域过程 (三层 min、KEK 封套).
    决策 5.6: 已经在 preview 时算定 (tool_id, declaration_type) → domain, confirm 不再
    拉 schema。
    """
    return {
        "source": decl.source,
        "user_token_in": decl.user_token_in,
        "user_token_name": decl.user_token_name,
        "forward": decl.forward,
        "captures": [
            {
                "kind": c.kind,
                "name": c.name,
                "path": c.path,
                "replay": c.replay,
                "expires_path": c.expires_path,
            }
            for c in decl.captures
        ],
        "path": decl.path,
        "method": decl.method,
        "body": decl.body,
    }


def _binding_view_status(binding: OfflineLoginBinding, *, now: int) -> str:
    """读路径视图状态 (TRD §8 路径 C): ``{active AND effective <= now}`` → ``expired``。

    返回字符串而非修改 ORM 对象本身, 避免脏检查把视图变化写回 DB。
    """
    if binding.status == OfflineLoginBindingStatus.ACTIVE and int(binding.effective_expires_at) <= now:
        return OfflineLoginBindingStatus.EXPIRED.value
    return binding.status.value if isinstance(binding.status, OfflineLoginBindingStatus) else str(binding.status)


def _resolve_scope(
    *,
    trigger: AppTrigger | None,
    scope_type: OfflineLoginBindingScope | None,
    scope_id: str | None,
) -> tuple[OfflineLoginBindingScope, str]:
    """scope 二选一入口归一化 (M2): ``trigger`` 形参(trigger 面板)或显式
    ``(scope_type, scope_id)`` (service_api 面板)。

    trigger 路径与 M1 语义逐字节一致 (``scope_id = trigger.id``)。
    """
    if trigger is not None:
        return OfflineLoginBindingScope.TRIGGER, str(trigger.id)
    if scope_type is None or not scope_id:
        raise OfflineLoginBindingError("trigger 与 (scope_type, scope_id) 必须提供其一")
    return scope_type, str(scope_id)


# ─────── Service ───────


class OfflineLoginBindingService:
    """业务编排入口。公开方法为 staticmethod, 与 ``AppTriggerService`` 等现有
    trigger 服务保持同一形态。``session`` 全部由调用方注入 (controller),
    service 不掌握 commit 边界 — 写方法是 flush-only。"""

    # ─────── list_eligibility ───────

    @staticmethod
    def list_eligibility(
        *,
        tenant_id: str,
        app: App,
        trigger: AppTrigger | None = None,
        scope_type: OfflineLoginBindingScope | None = None,
        scope_id: str | None = None,
        runtime_role: RuntimeRole | None = None,
        session: Session,
        desired_config_loader: Callable[..., Any] | None = None,
        request_cookies: dict[str, str] | None = None,
    ) -> list[EligibilityRow]:
        """列出该 scope 关联工具集中所有声明了 ``x-login-forward`` / ``x-login-exchange``
        的 (tool, registered_domain) 资格行, 域粒度去重 (TRD §3 + 决策 5.6)。

        - scope 入口二选一 (M2): ``trigger`` 形参(trigger 面板)或显式
          ``(scope_type, scope_id)`` (service_api 面板, scope_id = app.id)。
        - 数据源: ``Agent(app_id=app.id)`` → ``load_desired_config(runtime_role)``
          → ``config.tools.dify_tools[provider_type="api"]``
          → 按 ``provider_id`` 查 ``ApiToolProvider.schema`` → ``parse_login_forward``。
          trigger 面板 ``runtime_role`` 缺省 PREVIEW (与 M1 一致);
          service_api 面板由 controller 显式传 PUBLISHED (TRD §6)。
        - 单 schema 解析失败行级 tolerate, 整体不抛 (契约 §4.2 兜底)。
        - LEFT JOIN ``offline_login_bindings`` 按
          ``(tenant_id, scope_type, scope_id, registered_domain)``;
          ``current_binding_status_view`` 字段承载"读路径视图为 expired"语义, 不写 DB。
        - 当 ``request_cookies`` 非空且声明为 forward 类型 ``user_token_in="cookie"``
          时, 顺便算 ``cookie_natural_ttl_seconds`` / ``cookie_natural_expires_at``
          供前端"超自然寿命会 capped"提示 (决策 4 UX 透明化)。
        """
        resolved_scope_type, resolved_scope_id = _resolve_scope(
            trigger=trigger, scope_type=scope_type, scope_id=scope_id
        )
        providers = OfflineLoginBindingService._list_provider_declarations(
            session,
            tenant_id=tenant_id,
            app=app,
            desired_config_loader=desired_config_loader,
            runtime_role=runtime_role,
        )
        rows: list[EligibilityRow] = []
        now = int(time.time())
        cookies = request_cookies or {}
        for provider in providers:
            rd = _extract_registered_domain(provider.root)
            if not rd:
                continue
            for decl in provider.declarations:
                if decl.source == "x-login-forward":
                    decl_type: Literal["forward", "exchange"] = "forward"
                    cookie_name: str | None = (
                        decl.source_user_token_name if decl.source_user_token_in == "cookie" else None
                    )
                elif decl.source == "x-login-exchange":
                    decl_type = "exchange"
                    cookie_name = None
                else:
                    continue

                binding = OfflineLoginBindingService._find_binding_by_domain(
                    session,
                    tenant_id=tenant_id,
                    scope_type=resolved_scope_type,
                    scope_id=resolved_scope_id,
                    registered_domain_value=rd,
                )
                view_status = _binding_view_status(binding, now=now) if binding is not None else None

                cookie_natural_ttl_seconds: int | None = None
                cookie_natural_expires_at: int | None = None
                if decl_type == "forward" and decl.source_user_token_in == "cookie" and decl.source_user_token_name:
                    preview = OfflineLoginBindingService.preview_cookie_natural_lifetime(
                        cookies=cookies,
                        cookie_name=decl.source_user_token_name,
                    )
                    if preview is not None:
                        cookie_natural_ttl_seconds = preview["ttl_seconds"]
                        cookie_natural_expires_at = preview["expires_at"]

                rows.append(
                    EligibilityRow(
                        tool_id=provider.provider_id,
                        tool_title=provider.tool_title,
                        tool_index=provider.tool_index,
                        registered_domain=rd,
                        declaration_type=decl_type,
                        cookie_name=cookie_name,
                        cookie_natural_ttl_seconds=cookie_natural_ttl_seconds,
                        cookie_natural_expires_at=cookie_natural_expires_at,
                        current_binding=binding,
                        current_binding_status_view=view_status,
                    )
                )
        # 域去重: 同一 scope 同一 domain 取 schema 顺序第一个 (决策 5.6)
        seen: set[str] = set()
        deduped: list[EligibilityRow] = []
        for row in rows:
            if row.registered_domain in seen:
                continue
            seen.add(row.registered_domain)
            deduped.append(row)
        return deduped

    # ─────── capture_forward ───────

    @staticmethod
    def capture_forward(
        *,
        tenant_id: str,
        app: App,
        account: Account,
        declaration: LoginForwardDeclaration,
        registered_domain_value: str,
        request_cookies: dict[str, str],
        user_expires_policy: UserExpiresPolicy,
        trigger: AppTrigger | None = None,
        scope_type: OfflineLoginBindingScope | None = None,
        scope_id: str | None = None,
        custom_days: int | None = None,
        default_ttl_seconds: int = 0,
        session: Session,
    ) -> OfflineLoginBinding:
        """forward 类型直接落库: 从 ``request_cookies`` 取声明的 cookie 值,
        不调目标站, 延迟 < 100ms (决策 5.5 + TRD §4.1)。Flush-only, 调用方 commit。
        """
        if declaration.source_user_token_in != "cookie":
            raise MissingCookieError(cookie_name=declaration.source_user_token_name)
        cookie_value = request_cookies.get(declaration.source_user_token_name)
        if not cookie_value:
            raise MissingCookieError(cookie_name=declaration.source_user_token_name)

        now = int(time.time())
        item_expires_at = _resolve_item_expires_at_from_value(
            value=cookie_value,
            default_ttl_seconds=default_ttl_seconds,
            now=now,
        )

        items = [
            {
                "kind": "cookie",
                "name": declaration.user_token_name,
                "value": cookie_value,
                "domain": registered_domain_value,
                "path": "/",
                "secure": True,
                "http_only": True,
                "expires_at": item_expires_at,
                "source_host": registered_domain_value,
                "created_at": now,
            }
        ]
        return OfflineLoginBindingService._persist_binding(
            tenant_id=tenant_id,
            app=app,
            account=account,
            registered_domain_value=registered_domain_value,
            capture_source=CaptureSource.FORWARD,
            items=items,
            item_expires_at=item_expires_at,
            user_expires_policy=user_expires_policy,
            trigger=trigger,
            scope_type=scope_type,
            scope_id=scope_id,
            custom_days=custom_days,
            session=session,
        )

    # ─────── capture_exchange ───────

    @staticmethod
    def capture_exchange(
        *,
        tenant_id: str,
        app: App,
        account: Account,
        declaration: LoginForwardDeclaration,
        registered_domain_value: str,
        user_expires_policy: UserExpiresPolicy,
        exchange_url: str,
        trigger: AppTrigger | None = None,
        scope_type: OfflineLoginBindingScope | None = None,
        scope_id: str | None = None,
        custom_days: int | None = None,
        exchange_method: str = "post",
        default_ttl_seconds: int = 0,
        user_token: str = "",
        request_cookies: dict[str, str] | None = None,
        session_id: str = "",
        session: Session,
        perform_exchange_fn: Callable[..., bool] | None = None,
    ) -> OfflineLoginBinding:
        """exchange 类型: 复用 ``perform_login_exchange`` 调目标站 (决策 2 + TRD §4.2),
        通过 ``sink`` 参数把写盘目标从 Redis 替换为 PG binding。

        ``perform_exchange_fn`` 仅测试注入用; 生产缺省 ``perform_login_exchange``。
        ``user_token`` 由 controller 从平台层机制注入 (决策 2 信任链复用)。
        """
        # 单行链路缺省 0 → 按选定 policy 接线兜底 (缺陷修复, 对齐 bulk
        # ``_exchange_session_fallback_ttl``); 调用方显式传正值则短路 (bulk 语义不变)。
        if default_ttl_seconds <= 0:
            default_ttl_seconds = _exchange_session_fallback_ttl(user_expires_policy, custom_days)
        resolved_scope_type, resolved_scope_id = _resolve_scope(
            trigger=trigger, scope_type=scope_type, scope_id=scope_id
        )
        holder: dict[str, OfflineLoginBinding] = {}

        def _sink(ctx: LoginForwardContext, items: list[dict[str, Any]]) -> None:
            if not items:
                raise OfflineLoginBindingError("exchange 未捕获到任何 cookie/header")
            item_expires_at = max(int(c.get("expires_at") or 0) for c in items)
            binding = OfflineLoginBindingService._persist_binding(
                tenant_id=tenant_id,
                app=app,
                account=account,
                registered_domain_value=registered_domain_value,
                capture_source=CaptureSource.EXCHANGE,
                items=items,
                item_expires_at=item_expires_at,
                user_expires_policy=user_expires_policy,
                scope_type=resolved_scope_type,
                scope_id=resolved_scope_id,
                custom_days=custom_days,
                session=session,
            )
            holder["binding"] = binding

        # exchange 必须有真实 user_token(空 ticket 目标站 500)
        # 取值用 source_user_token_*(浏览器侧键名),与发送侧 user_token_in/name 解耦。
        effective_user_token = user_token
        if not effective_user_token:
            if declaration.source_user_token_in != "cookie":
                raise MissingCookieError(cookie_name=declaration.source_user_token_name)
            if request_cookies is None:
                raise MissingCookieError(cookie_name=declaration.source_user_token_name)
            effective_user_token = request_cookies.get(declaration.source_user_token_name) or ""
            if not effective_user_token:
                raise MissingCookieError(cookie_name=declaration.source_user_token_name)

        ctx = LoginForwardContext(
            tenant_id=tenant_id,
            user_id=account.id,
            actor_type="account",
            session_id=session_id,
            user_token=effective_user_token,
            allowlist=None,  # type: ignore[arg-type]
            forward_declaration=None,
            exchange_declaration=declaration,
            tool_key=f"{resolved_scope_type.value}:{resolved_scope_id}",
            exchange_url=exchange_url,
            exchange_method=exchange_method,
            default_ttl_seconds=default_ttl_seconds,
        )
        fn = perform_exchange_fn or perform_login_exchange
        fn(ctx, sink=_sink)
        return holder["binding"]

    # ─────── preview_capture / confirm_capture (两步授权) ───────

    @staticmethod
    def preview_capture(
        *,
        tenant_id: str,
        app: App,
        account: Account,
        tool_id: str,
        declaration_type: Literal["forward", "exchange"],
        registered_domain_value: str,
        request_cookies: dict[str, str],
        trigger: AppTrigger | None = None,
        scope_type: OfflineLoginBindingScope | None = None,
        scope_id: str | None = None,
        runtime_role: RuntimeRole | None = None,
        request_headers: dict[str, str] | None = None,
        default_ttl_seconds: int = 0,
        session: Session,
        perform_exchange_fn: Callable[..., bool] | None = None,
    ) -> dict[str, Any]:
        """两步授权的第 1 步 (preview → confirm)。

        - forward: 直接从 ``request_cookies`` 取声明 cookie 算 ``item_expires_at``, **不调目标站**;
        - exchange: 复用 ``perform_login_exchange`` 调目标站 (sink=collector),
          把捕获的 items 收集到内存, **不写 Redis 不写 PG**。

        最终 Redis 短 TTL 暂存:
            ``trigger_login_capture_preview:{tenant_id}:{preview_token}`` ← 5 min TTL；一
            次性 token, 由 confirm 一次性消费。

        返回 fields 由 controller 序列化到契约 §4.4 preview 响应 (决策 4 UX 透明化):
            ``preview_token``, ``capture_source``, ``registered_domain``,
            ``cookie_natural_ttl_seconds`` (= ``item_expires_at - now``),
            ``cookie_natural_expires_at`` (= ``item_expires_at``),
            ``items_summary`` = ``[{"kind", "name"}, ...]`` (脱敏 — 不出现 value)。

        决策 8 日志安全: ``items`` / ``items_summary.name`` 都可以出现在日志,
        ``items[*].value`` **绝不**进任何 log 字段。
        """
        resolved_scope_type, resolved_scope_id = _resolve_scope(
            trigger=trigger, scope_type=scope_type, scope_id=scope_id
        )
        declaration = OfflineLoginBindingService.load_declaration(
            tenant_id=tenant_id,
            app=app,
            trigger=trigger,
            tool_id=tool_id,
            declaration_type=declaration_type,
            runtime_role=runtime_role,
            session=session,
        )
        if declaration is None:
            raise DeclarationNotFoundError(f"no x-login-{declaration_type} declaration for tool_id={tool_id}")

        now = int(time.time())
        items: list[dict[str, Any]]

        if declaration_type == "forward":
            if declaration.source_user_token_in != "cookie":
                raise MissingCookieError(cookie_name=declaration.source_user_token_name)
            cookie_value = request_cookies.get(declaration.source_user_token_name)
            if not cookie_value:
                raise MissingCookieError(cookie_name=declaration.source_user_token_name)
            item_expires_at = _resolve_item_expires_at_from_value(
                value=cookie_value,
                default_ttl_seconds=default_ttl_seconds,
                now=now,
            )
            items = [
                {
                    "kind": "cookie",
                    "name": declaration.user_token_name,
                    "value": cookie_value,
                    "domain": registered_domain_value,
                    "path": "/",
                    "secure": True,
                    "http_only": True,
                    "expires_at": item_expires_at,
                    "source_host": registered_domain_value,
                    "created_at": now,
                }
            ]
            capture_source_value = CaptureSource.FORWARD.value
        else:
            exchange_url = OfflineLoginBindingService.load_exchange_url(
                tenant_id=tenant_id,
                app=app,
                trigger=trigger,
                tool_id=tool_id,
                runtime_role=runtime_role,
                session=session,
            )
            collector: dict[str, tuple[list[dict[str, Any]], int]] = {}

            def _sink_collector(ctx: LoginForwardContext, captured: list[dict[str, Any]]) -> None:
                if not captured:
                    raise OfflineLoginBindingError("exchange 未捕获到任何 cookie/header")
                collector["data"] = (
                    captured,
                    max(int(c.get("expires_at") or 0) for c in captured),
                )

            # exchange 类型: 用户真实 sso ticket 必须存在,否则目标站会拿空 ticket 500
            # source_user_token_* 是取值侧(浏览器/console 请求);与发往目标站的
            # user_token_in/name 解耦(声明 userToken.source, 缺省回落同名同向)。
            if declaration.source_user_token_in == "cookie":
                user_token_value = request_cookies.get(declaration.source_user_token_name)
                if not user_token_value:
                    raise MissingCookieError(cookie_name=declaration.source_user_token_name)
            else:
                user_token_value = (request_headers or {}).get(declaration.source_user_token_name)
                if not user_token_value:
                    raise MissingCookieError(cookie_name=declaration.source_user_token_name)
            ctx = LoginForwardContext(
                tenant_id=tenant_id,
                user_id=account.id,
                actor_type="account",
                session_id="",
                user_token=user_token_value,
                allowlist=None,  # type: ignore[arg-type]
                forward_declaration=None,
                exchange_declaration=declaration,
                tool_key=f"{resolved_scope_type.value}:{resolved_scope_id}",
                exchange_url=exchange_url,
                exchange_method="post",
                # 缺陷修复: preview 时刻用户尚未选定 policy, 不兜底 —— 无 Expires 的
                # session cookie 保留 expires_at=0 原始事实, confirm 按 policy 兜底。
                default_ttl_seconds=None,
            )
            fn = perform_exchange_fn or perform_login_exchange
            fn(ctx, sink=_sink_collector)
            items, item_expires_at = collector["data"]
            capture_source_value = CaptureSource.EXCHANGE.value

        # 决策 5.5 + 5.6 + 7 : preview 只见 (tool_id, declaration_type) → domain;
        # schema 顺序第一个 domain 已确定, 此处把 schema 内 dump 出来 declaration
        # 持久化进 preview, confirm 时按 dump 还原 (避免回查 schema、不依赖当时 schema 状态)。
        declaration_dump = _dump_declaration(declaration)
        preview_token = trigger_login_capture_preview.write_capture_preview(
            tenant_id=tenant_id,
            **(
                # trigger 面板路径保持泛化前 payload 形态(trigger_id 键位逐字节);
                # 显式 scope 路径走 scope_type/scope_id 键位 (M2)。
                {"trigger_id": resolved_scope_id}
                if resolved_scope_type == OfflineLoginBindingScope.TRIGGER
                else {"scope_type": resolved_scope_type.value, "scope_id": resolved_scope_id}
            ),
            registered_domain=registered_domain_value,
            declaration=declaration_dump,
            items=items,
            item_expires_at=item_expires_at,
            capture_source=capture_source_value,
        )

        cookie_natural_ttl_seconds: int | None
        cookie_natural_expires_at: int | None
        if declaration_type == "forward":
            # 决策 4 P5 修订: item_expires_at 是写库兜底值(now+TTL_CAP), 不能直接
            # 当作"自然寿命"暴露给前端。自然寿命应以用户实际持有的 cookie 为准 —
            # 走 preview_cookie_natural_lifetime 严格的 JWT-only 路径, 拿不到就 None,
            # 让前端走"无法预知"分支。否则 90 天兜底值会伪装成自然寿命。
            natural = OfflineLoginBindingService.preview_cookie_natural_lifetime(
                cookies=request_cookies,
                cookie_name=declaration.source_user_token_name,
                default_ttl_seconds=default_ttl_seconds,
            )
            if natural is None:
                cookie_natural_ttl_seconds = None
                cookie_natural_expires_at = None
            else:
                cookie_natural_ttl_seconds = natural["ttl_seconds"]
                cookie_natural_expires_at = natural["expires_at"]
        else:
            if item_expires_at > 0:
                cookie_natural_ttl_seconds = max(0, item_expires_at - now)
                cookie_natural_expires_at = item_expires_at
            else:
                # 缺陷修复: 全部捕获项均无自然寿命(session cookie 未兜底定格) →
                # 对前端暴露 None, 走"无法预知"分支并禁用 follow_cookie。
                cookie_natural_ttl_seconds = None
                cookie_natural_expires_at = None
        items_summary = [{"kind": str(c.get("kind") or ""), "name": str(c.get("name") or "")} for c in items]
        logger.info(
            "offline_login_binding preview issued tenant_id=%s scope_type=%s scope_id=%s "
            "capture_source=%s items_count=%s item_expires_at=%s",
            tenant_id,
            resolved_scope_type.value,
            resolved_scope_id,
            capture_source_value,
            len(items),
            item_expires_at,
        )
        return {
            "preview_token": preview_token,
            "capture_source": capture_source_value,
            "registered_domain": registered_domain_value,
            "cookie_natural_ttl_seconds": cookie_natural_ttl_seconds,
            "cookie_natural_expires_at": cookie_natural_expires_at,
            "items_summary": items_summary,
        }

    @staticmethod
    def confirm_capture(
        *,
        tenant_id: str,
        app: App,
        account: Account,
        preview_token: str,
        user_expires_policy: UserExpiresPolicy,
        custom_days: int | None,
        session: Session,
    ) -> OfflineLoginBinding:
        """两步授权的第 2 步: 拿 ``preview_token`` 出 Redis 暂存 → ``_persist_binding`` 落 PG,
        一次性消费 (dec 决策 8: preview 短寿命 + 一次性 + tenant 一致校验).

        失败:
        - ``read_capture_preview`` 返回 None / trigger_id / registered_domain 与 token 内
          的字段不一致 → ``PreviewNotFoundError`` (controller 译 400 invalid_input, 资源隐藏).
        - ``_persist_binding`` 自身冲突 → ``BindingConflictError`` 冒泡 (决策 5.6 三层 min
          逻辑与首次创建完全等价).
        """
        preview = trigger_login_capture_preview.read_capture_preview(tenant_id=tenant_id, preview_token=preview_token)
        if preview is None:
            raise PreviewNotFoundError("preview_token invalid or expired")

        # scope 分派 (M2): 旧 trigger 面板 token 只有 ``trigger_id`` 键;
        # M2 显式 scope token 带 ``scope_type``/``scope_id`` 键。
        raw_scope_type = str(preview.get("scope_type") or "")
        registered_domain_value = str(preview.get("registered_domain") or "")
        capture_source_value = str(preview.get("capture_source") or "")
        items = preview.get("items") or []
        item_expires_at = int(preview.get("item_expires_at") or 0)
        if raw_scope_type:
            resolved_scope_id = str(preview.get("scope_id") or "")
            try:
                resolved_scope_type = OfflineLoginBindingScope(raw_scope_type)
            except ValueError as exc:
                raise PreviewNotFoundError("preview_token malformed scope_type") from exc
            if not resolved_scope_id:
                raise PreviewNotFoundError("preview_token malformed payload")
            # service_api scope 的归属校验: scope_id 必须就是当前 app
            # (resource 隐藏语义,与 trigger 路径的 trigger.app_id 校验同级)。
            if resolved_scope_type == OfflineLoginBindingScope.SERVICE_API and resolved_scope_id != app.id:
                raise PreviewNotFoundError("preview_token scope not in app boundary")
        else:
            resolved_scope_type = OfflineLoginBindingScope.TRIGGER
            resolved_scope_id = str(preview.get("trigger_id") or "")
            if not resolved_scope_id:
                raise PreviewNotFoundError("preview_token malformed payload")
            trigger = session.scalar(
                select(AppTrigger).where(
                    AppTrigger.tenant_id == tenant_id,
                    AppTrigger.id == resolved_scope_id,
                )
            )
            if trigger is None or trigger.app_id != app.id:
                # 跨 tenant / 跨 app 隐藏存在 (与 controller _load_trigger_or_404 一致的资源隐藏)
                raise PreviewNotFoundError("preview_token trigger not in app scope")

        if not registered_domain_value or not items:
            raise PreviewNotFoundError("preview_token malformed payload")
        if capture_source_value not in (CaptureSource.FORWARD.value, CaptureSource.EXCHANGE.value):
            raise PreviewNotFoundError("preview_token malformed capture_source")
        if capture_source_value == CaptureSource.EXCHANGE.value:
            # 缺陷修复: exchange preview 不兜底暂存 expires_at=0 原始项,
            # confirm 按选定 policy 兜底 (follow_cookie → 1 天; custom_days=N → N 天)。
            item_expires_at = _apply_exchange_session_fallback(
                items,
                item_expires_at,
                policy=user_expires_policy,
                custom_days=custom_days,
                now=int(time.time()),
            )
        if item_expires_at <= 0:
            raise PreviewNotFoundError("preview_token malformed payload")

        binding = OfflineLoginBindingService._persist_binding(
            tenant_id=tenant_id,
            app=app,
            account=account,
            registered_domain_value=registered_domain_value,
            capture_source=CaptureSource(capture_source_value),
            items=items,
            item_expires_at=item_expires_at,
            user_expires_policy=user_expires_policy,
            scope_type=resolved_scope_type,
            scope_id=resolved_scope_id,
            custom_days=custom_days,
            session=session,
        )
        trigger_login_capture_preview.delete_capture_preview(tenant_id=tenant_id, preview_token=preview_token)
        logger.info(
            "offline_login_binding preview confirmed tenant_id=%s scope_type=%s scope_id=%s "
            "binding_id=%s capture_source=%s",
            tenant_id,
            resolved_scope_type.value,
            resolved_scope_id,
            binding.id,
            capture_source_value,
        )
        return binding

    # ─────── _persist_binding (内部) ───────

    @staticmethod
    def _persist_binding(
        *,
        tenant_id: str,
        app: App,
        account: Account,
        registered_domain_value: str,
        capture_source: CaptureSource,
        items: list[dict[str, Any]],
        item_expires_at: int,
        user_expires_policy: UserExpiresPolicy,
        custom_days: int | None,
        session: Session,
        trigger: AppTrigger | None = None,
        scope_type: OfflineLoginBindingScope | None = None,
        scope_id: str | None = None,
    ) -> OfflineLoginBinding:
        """统一持久化 (TRD §5):
        1. 冲突检测: 同 (tenant, scope, domain) 已有 active → ``BindingConflictError``。
        2. 三层 min 算 ``effective_expires_at`` (决策 4)。
        3. KEK + AES-GCM 封套。
        4. INSERT + flush (调用方决定 commit 边界)。

        ``effective_expires_at <= now`` → ``status=expired, revoked_reason=CAP_FLOOR``
        (写入路径 settle, 决策 6 路径 C)。

        日志只放结构化 metadata, 不出现明文敏感词 (决策 8)。
        """
        resolved_scope_type, resolved_scope_id = _resolve_scope(
            trigger=trigger, scope_type=scope_type, scope_id=scope_id
        )
        existing = OfflineLoginBindingService._find_binding_by_domain(
            session,
            tenant_id=tenant_id,
            scope_type=resolved_scope_type,
            scope_id=resolved_scope_id,
            registered_domain_value=registered_domain_value,
        )
        if existing is not None and existing.status == OfflineLoginBindingStatus.ACTIVE:
            raise BindingConflictError(
                f"binding already active for (tenant, scope, domain)=({tenant_id}, "
                f"{resolved_scope_type.value}:{resolved_scope_id}, {registered_domain_value})"
            )

        now = int(time.time())
        ttl_cap = int(dify_config.TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS)
        effective = _compute_effective_expires_at(
            item_expires_at=item_expires_at,
            user_expires_policy=user_expires_policy,
            custom_days=custom_days,
            now=now,
            ttl_cap_seconds=ttl_cap,
        )

        # KEK/AAD 以 scope_id 为盐:trigger 行 scope_id=trigger.id(与泛化前
        # (tenant, trigger, domain) 盐逐字节一致,零重加密);service_api 行 scope_id=app.id。
        kek = derive_kek(tenant_id, resolved_scope_id, registered_domain_value, version=1)
        aad = build_aad(tenant_id, resolved_scope_id, registered_domain_value, version=1)
        wrapped = seal_capture(kek, items, aad=aad)

        initial_status = OfflineLoginBindingStatus.ACTIVE
        revoked_reason: RevokedReason | None = None
        if effective <= now:
            initial_status = OfflineLoginBindingStatus.EXPIRED
            revoked_reason = RevokedReason.CAP_FLOOR

        binding = OfflineLoginBinding(
            tenant_id=tenant_id,
            app_id=app.id,
            scope_type=resolved_scope_type,
            scope_id=resolved_scope_id,
            account_id=account.id,
            registered_domain=registered_domain_value,
            capture_source=capture_source,
            wrapped_capture=wrapped,
            item_expires_at=item_expires_at,
            effective_expires_at=effective,
            user_expires_policy=user_expires_policy,
            custom_days=custom_days,
            status=initial_status,
            revoked_reason=revoked_reason,
        )
        session.add(binding)
        session.flush()
        logger.info(
            "offline_login_binding persisted tenant_id=%s scope_type=%s scope_id=%s binding_id=%s "
            "capture_source=%s status=%s effective_expires_at=%s",
            tenant_id,
            resolved_scope_type.value,
            resolved_scope_id,
            binding.id,
            capture_source.value,
            initial_status.value,
            effective,
        )
        return binding

    # ─────── CRUD ───────

    @staticmethod
    def list_bindings_by_trigger(
        *, tenant_id: str, app: App, trigger: AppTrigger, session: Session
    ) -> list[OfflineLoginBinding]:
        """列该 trigger 下所有 binding (不过滤 status;视图调整由 controller / 序列化层负责)。"""
        return OfflineLoginBindingService.list_bindings_by_scope(
            tenant_id=tenant_id,
            app=app,
            scope_type=OfflineLoginBindingScope.TRIGGER,
            scope_id=str(trigger.id),
            session=session,
        )

    @staticmethod
    def list_bindings_by_scope(
        *,
        tenant_id: str,
        app: App,
        scope_type: OfflineLoginBindingScope,
        scope_id: str,
        session: Session,
    ) -> list[OfflineLoginBinding]:
        """列该 scope 下所有 binding (M2 scope 化;不过滤 status)。"""
        stmt = (
            select(OfflineLoginBinding)
            .where(
                OfflineLoginBinding.tenant_id == tenant_id,
                OfflineLoginBinding.app_id == app.id,
                OfflineLoginBinding.scope_type == scope_type,
                OfflineLoginBinding.scope_id == scope_id,
            )
            .order_by(OfflineLoginBinding.created_at, OfflineLoginBinding.id)
        )
        return list(session.scalars(stmt).all())

    @staticmethod
    def get_binding(*, tenant_id: str, binding_id: str, session: Session) -> OfflineLoginBinding | None:
        """按 id 读 binding; tenant 不属返 None (资源隐藏 → controller 译 404)。"""
        return session.scalar(
            select(OfflineLoginBinding).where(
                OfflineLoginBinding.tenant_id == tenant_id,
                OfflineLoginBinding.id == binding_id,
            )
        )

    @staticmethod
    def revoke(
        *,
        tenant_id: str,
        binding: OfflineLoginBinding,
        current_user_id: str,
        session: Session,
    ) -> OfflineLoginBinding:
        """主动撤销 (契约 §4.8): status=revoked; 幂等(已 revoked / 已 expired 也返 200)。"""
        if binding.status != OfflineLoginBindingStatus.REVOKED:
            binding.status = OfflineLoginBindingStatus.REVOKED
            binding.revoked_at = naive_utc_now()
            binding.revoked_by = current_user_id
            binding.revoked_reason = RevokedReason.MANUAL
        session.add(binding)
        session.flush()
        logger.info(
            "offline_login_binding revoked tenant_id=%s binding_id=%s status=revoked",
            tenant_id,
            binding.id,
        )
        return binding

    @staticmethod
    def delete_binding(*, tenant_id: str, binding: OfflineLoginBinding, session: Session) -> None:
        """软删除 (契约 §4.9): 语义同 revoke, 由 controller 决定走哪条。"""
        if binding.status != OfflineLoginBindingStatus.REVOKED:
            binding.status = OfflineLoginBindingStatus.REVOKED
            binding.revoked_at = naive_utc_now()
            binding.revoked_reason = RevokedReason.MANUAL
            session.add(binding)
            session.flush()
        logger.info(
            "offline_login_binding soft-deleted tenant_id=%s binding_id=%s",
            tenant_id,
            binding.id,
        )

    # ─────── recapture ───────

    @staticmethod
    def recapture(
        *,
        tenant_id: str,
        binding: OfflineLoginBinding,
        declaration: LoginForwardDeclaration,
        request_cookies: dict[str, str] | None = None,
        user_expires_policy: UserExpiresPolicy | None = None,
        custom_days: int | None = None,
        exchange_url: str = "",
        exchange_method: str = "post",
        default_ttl_seconds: int = 0,
        user_token: str = "",
        session_id: str = "",
        session: Session,
        perform_exchange_fn: Callable[..., bool] | None = None,
    ) -> OfflineLoginBinding:
        """重捕获 (契约 §4.4): 按原 ``capture_source`` 走 forward / exchange 分支。
        成功 → 覆写 ``wrapped_capture`` / ``item_expires_at`` / ``effective_expires_at``,
        ``status`` 重置回 active, 清空 ``revoked_*``。
        失败 → 不改原 binding (仅刷 ``updated_at``), 返回原 binding。

        与首次创建走不同路径 — 不冲突检测 (本 binding 自己就是 active), 直接 UPDATE。
        """
        policy = user_expires_policy if user_expires_policy is not None else binding.user_expires_policy
        days = custom_days if custom_days is not None else binding.custom_days
        try:
            if binding.capture_source == CaptureSource.FORWARD:
                if request_cookies is None:
                    raise MissingCookieError(cookie_name=declaration.source_user_token_name)
                cookie_value = request_cookies.get(declaration.source_user_token_name)
                if not cookie_value:
                    raise MissingCookieError(cookie_name=declaration.source_user_token_name)
                now = int(time.time())
                item_expires_at = _resolve_item_expires_at_from_value(
                    value=cookie_value,
                    default_ttl_seconds=default_ttl_seconds,
                    now=now,
                )
                items: list[dict[str, Any]] = [
                    {
                        "kind": "cookie",
                        "name": declaration.user_token_name,
                        "value": cookie_value,
                        "domain": binding.registered_domain,
                        "path": "/",
                        "secure": True,
                        "http_only": True,
                        "expires_at": item_expires_at,
                        "source_host": binding.registered_domain,
                        "created_at": now,
                    }
                ]
            else:
                # 单行链路缺省 0 → 按解析后的 policy(缺省沿用行内值)接线兜底
                # (缺陷修复, 对齐 bulk); 调用方显式传正值则短路。
                if default_ttl_seconds <= 0:
                    default_ttl_seconds = _exchange_session_fallback_ttl(policy, days)
                holder: dict[str, tuple[list[dict[str, Any]], int]] = {}

                def _sink(ctx: LoginForwardContext, captured: list[dict[str, Any]]) -> None:
                    if not captured:
                        raise OfflineLoginBindingError("exchange 未捕获到任何 cookie/header")
                    holder["data"] = (
                        captured,
                        max(int(c.get("expires_at") or 0) for c in captured),
                    )

                # exchange 重捕获同样需要真实 user_token(空 ticket 会让目标站 500)
                effective_user_token = user_token
                if not effective_user_token:
                    if declaration.source_user_token_in != "cookie":
                        raise MissingCookieError(cookie_name=declaration.source_user_token_name)
                    if request_cookies is None:
                        raise MissingCookieError(cookie_name=declaration.source_user_token_name)
                    effective_user_token = request_cookies.get(declaration.source_user_token_name) or ""
                    if not effective_user_token:
                        raise MissingCookieError(cookie_name=declaration.source_user_token_name)

                ctx = LoginForwardContext(
                    tenant_id=tenant_id,
                    user_id=binding.account_id,
                    actor_type="account",
                    session_id=session_id,
                    user_token=effective_user_token,
                    allowlist=None,  # type: ignore[arg-type]
                    forward_declaration=None,
                    exchange_declaration=declaration,
                    tool_key=f"{binding.scope_type.value}:{binding.scope_id}",
                    exchange_url=exchange_url,
                    exchange_method=exchange_method,
                    default_ttl_seconds=default_ttl_seconds,
                )
                fn = perform_exchange_fn or perform_login_exchange
                fn(ctx, sink=_sink)
                items, item_expires_at = holder["data"]
        except OfflineLoginBindingError:
            session.flush()  # touch updated_at only, 不改其它字段
            logger.info(
                "offline_login_binding recapture failed tenant_id=%s binding_id=%s capture_source=%s",
                tenant_id,
                binding.id,
                binding.capture_source.value,
            )
            return binding

        now = int(time.time())
        ttl_cap = int(dify_config.TRIGGER_LOGIN_BINDING_TTL_CAP_SECONDS)
        effective = _compute_effective_expires_at(
            item_expires_at=item_expires_at,
            user_expires_policy=policy,
            custom_days=days,
            now=now,
            ttl_cap_seconds=ttl_cap,
        )
        kek = derive_kek(tenant_id, binding.scope_id, binding.registered_domain, version=binding.tenant_capture_version)
        aad = build_aad(tenant_id, binding.scope_id, binding.registered_domain, version=binding.tenant_capture_version)
        wrapped = seal_capture(kek, items, aad=aad)

        binding.wrapped_capture = wrapped
        binding.item_expires_at = item_expires_at
        binding.effective_expires_at = effective
        binding.user_expires_policy = policy
        binding.custom_days = days
        binding.status = OfflineLoginBindingStatus.ACTIVE
        binding.revoked_at = None
        binding.revoked_by = None
        binding.revoked_reason = None
        session.add(binding)
        session.flush()
        logger.info(
            "offline_login_binding recaptured tenant_id=%s binding_id=%s capture_source=%s "
            "status=active effective_expires_at=%s",
            tenant_id,
            binding.id,
            binding.capture_source.value,
            effective,
        )
        return binding

    # ─────── preview_recapture / confirm_recapture (两步重授权) ───────
    #
    # 与 create 的 preview→confirm 对称 (决策 4 UX 透明化):
    # 让前端在真正落库前拿到新 cookie 的真实寿命,用户确认或调整 policy 后才 UPDATE。
    # 与 recapture 单步不同之处在于: UPDATE 语义保持不变 (同行 binding_id 不变),
    # 只是把"探测 + 落库"拆成两段,中间用 5 min Redis preview_token 暂存。

    @staticmethod
    def preview_recapture(
        *,
        tenant_id: str,
        binding: OfflineLoginBinding,
        declaration: LoginForwardDeclaration,
        request_cookies: dict[str, str] | None = None,
        request_headers: dict[str, str] | None = None,
        exchange_url: str = "",
        exchange_method: str = "post",
        default_ttl_seconds: int = 0,
        user_token: str = "",
        session: Session,
        perform_exchange_fn: Callable[..., bool] | None = None,
    ) -> dict[str, Any]:
        """两步重授权第 1 步 (preview_recapture → confirm_recapture)。

        行为与 ``preview_capture`` 对称, 差别:
        - 不查 (tenant, trigger, domain) 冲突 — 本身就是替换该 binding
        - Redis preview payload 内额外塞 ``binding_id``, confirm 校验匹配

        失败抛 ``MissingCookieError`` / ``OfflineLoginBindingError`` (与 preview_capture 相同)。
        """
        now = int(time.time())
        items: list[dict[str, Any]]

        if binding.capture_source == CaptureSource.FORWARD:
            if declaration.source_user_token_in != "cookie":
                raise MissingCookieError(cookie_name=declaration.source_user_token_name)
            if request_cookies is None:
                raise MissingCookieError(cookie_name=declaration.source_user_token_name)
            cookie_value = request_cookies.get(declaration.source_user_token_name)
            if not cookie_value:
                raise MissingCookieError(cookie_name=declaration.source_user_token_name)
            item_expires_at = _resolve_item_expires_at_from_value(
                value=cookie_value,
                default_ttl_seconds=default_ttl_seconds,
                now=now,
            )
            items = [
                {
                    "kind": "cookie",
                    "name": declaration.user_token_name,
                    "value": cookie_value,
                    "domain": binding.registered_domain,
                    "path": "/",
                    "secure": True,
                    "http_only": True,
                    "expires_at": item_expires_at,
                    "source_host": binding.registered_domain,
                    "created_at": now,
                }
            ]
        else:
            holder: dict[str, tuple[list[dict[str, Any]], int]] = {}

            def _sink(ctx: LoginForwardContext, captured: list[dict[str, Any]]) -> None:
                if not captured:
                    raise OfflineLoginBindingError("exchange 未捕获到任何 cookie/header")
                holder["data"] = (
                    captured,
                    max(int(c.get("expires_at") or 0) for c in captured),
                )

            # exchange 重捕获同样需要真实 user_token(空 ticket 会让目标站 500)
            effective_user_token = user_token
            if not effective_user_token:
                if declaration.source_user_token_in == "cookie":
                    if request_cookies is None:
                        raise MissingCookieError(cookie_name=declaration.source_user_token_name)
                    effective_user_token = request_cookies.get(declaration.source_user_token_name) or ""
                else:
                    effective_user_token = (request_headers or {}).get(declaration.source_user_token_name) or ""
                if not effective_user_token:
                    raise MissingCookieError(cookie_name=declaration.source_user_token_name)

            ctx = LoginForwardContext(
                tenant_id=tenant_id,
                user_id=binding.account_id,
                actor_type="account",
                session_id="",
                user_token=effective_user_token,
                allowlist=None,  # type: ignore[arg-type]
                forward_declaration=None,
                exchange_declaration=declaration,
                tool_key=f"{binding.scope_type.value}:{binding.scope_id}",
                exchange_url=exchange_url,
                exchange_method=exchange_method,
                # 缺陷修复: preview 时刻用户尚未选定 policy, 不兜底 —— 与
                # preview_capture 同一语义, confirm_recapture 按 policy 兜底。
                default_ttl_seconds=None,
            )
            fn = perform_exchange_fn or perform_login_exchange
            fn(ctx, sink=_sink)
            items, item_expires_at = holder["data"]

        declaration_dump = _dump_declaration(declaration)
        preview_token = trigger_login_capture_preview.write_capture_preview(
            tenant_id=tenant_id,
            **(
                # trigger binding 保持泛化前 payload 形态(trigger_id 键位逐字节);
                # 其余 scope (M2 service_api) 走 scope_type/scope_id 键位。
                {"trigger_id": binding.scope_id}
                if binding.scope_type == OfflineLoginBindingScope.TRIGGER
                else {"scope_type": binding.scope_type.value, "scope_id": binding.scope_id}
            ),
            registered_domain=binding.registered_domain,
            declaration=declaration_dump,
            items=items,
            item_expires_at=item_expires_at,
            capture_source=binding.capture_source.value,
            binding_id=binding.id,
        )

        # 自然寿命展示与 preview_capture 对齐: forward 走严格 JWT-only 路径,
        # exchange 取捕获项 max(expires_at)。
        cookie_natural_ttl_seconds: int | None
        cookie_natural_expires_at: int | None
        if binding.capture_source == CaptureSource.FORWARD:
            natural = OfflineLoginBindingService.preview_cookie_natural_lifetime(
                cookies=request_cookies or {},
                cookie_name=declaration.source_user_token_name,
                default_ttl_seconds=default_ttl_seconds,
            )
            if natural is None:
                cookie_natural_ttl_seconds = None
                cookie_natural_expires_at = None
            else:
                cookie_natural_ttl_seconds = natural["ttl_seconds"]
                cookie_natural_expires_at = natural["expires_at"]
        else:
            if item_expires_at > 0:
                cookie_natural_ttl_seconds = max(0, item_expires_at - now)
                cookie_natural_expires_at = item_expires_at
            else:
                # 缺陷修复: 全部捕获项均无自然寿命 → None (与 preview_capture 同)。
                cookie_natural_ttl_seconds = None
                cookie_natural_expires_at = None

        items_summary = [{"kind": str(c.get("kind") or ""), "name": str(c.get("name") or "")} for c in items]
        logger.info(
            "offline_login_binding preview_recapture issued tenant_id=%s binding_id=%s "
            "capture_source=%s items_count=%s item_expires_at=%s",
            tenant_id,
            binding.id,
            binding.capture_source.value,
            len(items),
            item_expires_at,
        )
        return {
            "preview_token": preview_token,
            "capture_source": binding.capture_source.value,
            "registered_domain": binding.registered_domain,
            "binding_id": binding.id,
            "cookie_natural_ttl_seconds": cookie_natural_ttl_seconds,
            "cookie_natural_expires_at": cookie_natural_expires_at,
            "items_summary": items_summary,
        }

    @staticmethod
    def confirm_recapture(
        *,
        tenant_id: str,
        binding: OfflineLoginBinding,
        preview_token: str,
        user_expires_policy: UserExpiresPolicy,
        custom_days: int | None,
        session: Session,
    ) -> OfflineLoginBinding:
        """两步重授权第 2 步: 校验 preview_token → UPDATE 该 binding 行.

        - token 缺失 / tenant 不匹配 / binding_id 不匹配 → ``PreviewNotFoundError``
        - 其余流程与 ``recapture`` 后半段一致: 重算 effective / 重加密 / UPDATE 同行

        与首次创建 ``_persist_binding`` 不同 — 不做 (tenant, trigger, domain) 冲突检测,
        binding 自己就是这条记录。
        """
        preview = trigger_login_capture_preview.read_capture_preview(tenant_id=tenant_id, preview_token=preview_token)
        if preview is None:
            raise PreviewNotFoundError("preview_token invalid or expired")
        if str(preview.get("binding_id") or "") != binding.id:
            # token 是为别的 binding 签发的; controller 译 400 资源隐藏
            raise PreviewNotFoundError("preview_token binding mismatch")
        # scope 一致性防御 (M2): 旧 trigger 面板 token 无 scope_type 键, 缺省按 trigger 处理
        # (与泛化前形态兼容); 显式 scope token 必须与 binding 行内 scope 完全一致。
        payload_scope_type = str(preview.get("scope_type") or OfflineLoginBindingScope.TRIGGER.value)
        payload_scope_id = str(preview.get("scope_id") or preview.get("trigger_id") or "")
        if payload_scope_type != binding.scope_type.value or (
            payload_scope_id and payload_scope_id != binding.scope_id
        ):
            raise PreviewNotFoundError("preview_token scope mismatch")
        items = preview.get("items") or []
        item_expires_at = int(preview.get("item_expires_at") or 0)
        if not items:
            raise PreviewNotFoundError("preview_token malformed payload")
        if str(preview.get("capture_source") or "") == CaptureSource.EXCHANGE.value:
            # 缺陷修复: 与 confirm_capture 同 —— preview 不兜底暂存的 expires_at=0
            # 项按选定 policy 兜底重写。
            item_expires_at = _apply_exchange_session_fallback(
                items,
                item_expires_at,
                policy=user_expires_policy,
                custom_days=custom_days,
                now=int(time.time()),
            )
        if item_expires_at <= 0:
            raise PreviewNotFoundError("preview_token malformed payload")

        now = int(time.time())
        ttl_cap = _default_ttl_cap_seconds()
        effective = _compute_effective_expires_at(
            item_expires_at=item_expires_at,
            user_expires_policy=user_expires_policy,
            custom_days=custom_days,
            now=now,
            ttl_cap_seconds=ttl_cap,
        )
        kek = derive_kek(tenant_id, binding.scope_id, binding.registered_domain, version=binding.tenant_capture_version)
        aad = build_aad(tenant_id, binding.scope_id, binding.registered_domain, version=binding.tenant_capture_version)
        wrapped = seal_capture(kek, items, aad=aad)

        binding.wrapped_capture = wrapped
        binding.item_expires_at = item_expires_at
        binding.effective_expires_at = effective
        binding.user_expires_policy = user_expires_policy
        binding.custom_days = custom_days
        binding.status = OfflineLoginBindingStatus.ACTIVE
        binding.revoked_at = None
        binding.revoked_by = None
        binding.revoked_reason = None
        session.add(binding)
        session.flush()

        trigger_login_capture_preview.delete_capture_preview(tenant_id=tenant_id, preview_token=preview_token)
        logger.info(
            "offline_login_binding confirm_recapture tenant_id=%s binding_id=%s effective_expires_at=%s",
            tenant_id,
            binding.id,
            effective,
        )
        return binding

    # ─────── 公开 helpers ───────

    @staticmethod
    def preview_cookie_natural_lifetime(
        cookies: dict[str, str],
        cookie_name: str,
        default_ttl_seconds: int = 0,
    ) -> dict[str, int] | None:
        """从 cookies 字典解出 cookie 的自然寿命, 供 eligibility 预览用 (决策 4 UX 透明化)。

        返回 ``{"ttl_seconds": int, "expires_at": int}``;以下情况返回 ``None``:
        - ``cookie_name`` 不在 ``cookies`` 中或值为空;
        - cookie 值不是合法 JWT 且声明未提供 ``default_ttl_seconds``(P5 决策 4 修订:
          预览语义应与写库解耦, 拿不到任一者时返回 ``None`` 让前端走"未知"分支,
          而不是把平台上限伪造成自然寿命)。
        """
        if cookie_name not in cookies or not cookies[cookie_name]:
            return None
        value = cookies[cookie_name]
        now = int(time.time())
        jwt_exp = _try_jwt_exp(value)
        if jwt_exp:
            return {"ttl_seconds": max(0, jwt_exp - now), "expires_at": jwt_exp}
        if default_ttl_seconds and default_ttl_seconds > 0:
            return {"ttl_seconds": default_ttl_seconds, "expires_at": now + default_ttl_seconds}
        return None

    # ─────── bulk_authorize (app-bulk-login-binding 后端 TRD §5/§9 v2) ───────

    @staticmethod
    def bulk_authorize(
        *,
        app: App,
        tenant_id: str,
        account: Account,
        cookies: Mapping[str, str],
        items: Sequence[BulkAuthorizeItem],
        session: Session,
        desired_config_loader: Callable[..., Any] | None = None,
        perform_exchange_fn: Callable[..., bool] | None = None,
    ) -> BulkAuthorizeResult:
        """App 级选择式一键授权 (v2, 契约 §12.2 / ADR 决策 8): 对 ``items``
        指定的每个 (scope, domain, tool) 行按**行内策略**串行执行 SAVEPOINT
        捕获 (决策 2: active 行无短路一律 recapture; 决策 3: best-effort,
        行失败聚合 reason_code, 不中断其他行)。

        - 全量前置校验 (scope 域 / policy 联合 / 去重) 在任何捕获与扩展之前
          抛出: ``BulkConfigInvalidPolicyError`` (→ 400 ``invalid_policy``)、
          ``BulkItemsDuplicateError`` / ``BulkItemNotEligibleError``
          (→ 400 ``invalid_param``);v1 的 ``bulk_config_missing`` /
          ``bulk_disabled`` 整体闸已随 items 驱动下线 (契约 §12.2)。
        - ``items`` 为空 → 直接返回 ``total_rows=0``, 不做 eligibility 展开。
        - item 定位字段必须命中当前 eligibility 行且 ``declaration_type`` 一致,
          未命中说明前端快照过期或越权 scope → ``BulkItemNotEligibleError``。
        - 捕获成功后行级 ``user_expires_policy / custom_days`` 按 item 值持久化
          (行级回源, 决策 8; 与单行授权同语义)。

        仅 flush, 不 commit — Session 由 controller 持有并提交, 与既有写方法
        同一约定。``cookies`` 从 controller 全量透传, 仅驻当前调用栈, 由
        ``capture_*`` 内部按声明单键取值; **禁止**出现在任何 logger 调用
        (红线)。``desired_config_loader`` 是远程调用链路的配置注入缝
        (决策 7; ``enabled_remote`` 开关已随 v3.5 删除 — 密钥颁发即开启),
        本期 console / service-api controller 均恒传 ``None``;
        ``perform_exchange_fn`` 仅测试注入, 透传给 ``capture_exchange`` /
        ``recapture``。
        """
        started = time.monotonic()
        _validate_bulk_items(items)

        resolved: list[tuple[_BulkRowInput, BulkAuthorizeItem]] = []
        if items:
            rows_by_key = {
                (row.scope_type, row.scope_id, row.tool_id, row.registered_domain): row
                for row in _list_eligibility_all_scopes(
                    tenant_id=tenant_id,
                    app=app,
                    cookies=cookies,
                    session=session,
                    desired_config_loader=desired_config_loader,
                )
            }
            # 解析同样在捕获循环之前完成: 任何一行不匹配 → 整体 400, 不落半子。
            resolved = _resolve_bulk_items(items=items, rows_by_key=rows_by_key)

        succeeded: list[BulkRowSuccess] = []
        failed: list[BulkRowFailure] = []
        for row, item in resolved:
            outcome = _capture_row_safe(
                row=row,
                app=app,
                tenant_id=tenant_id,
                account=account,
                cookies=cookies,
                policy=item.user_expires_policy,
                custom_days=item.custom_days,
                session=session,
                perform_exchange_fn=perform_exchange_fn,
            )
            if isinstance(outcome, BulkRowSuccess):
                succeeded.append(outcome)
            else:
                failed.append(outcome)

        duration_ms = int((time.monotonic() - started) * 1000)
        # 审计单条; 只有结构化 metadata, 绝无 cookies/明文 (红线)。
        logger.info(
            "offline_login_binding bulk_authorize tenant_id=%s app_id=%s "
            "total_rows=%d succeeded=%d failed=%d duration_ms=%d",
            tenant_id,
            app.id,
            len(resolved),
            len(succeeded),
            len(failed),
            duration_ms,
        )
        return BulkAuthorizeResult(
            total_rows=len(resolved), succeeded=succeeded, failed=failed, duration_ms=duration_ms
        )

    @staticmethod
    def load_declaration(
        *,
        tenant_id: str,
        app: App,
        trigger: AppTrigger | None = None,
        tool_id: str,
        declaration_type: Literal["forward", "exchange"],
        runtime_role: RuntimeRole | None = None,
        session: Session,
    ) -> LoginForwardDeclaration | None:
        """按 ``(tool_id, declaration_type)`` 在 eligibility 计算路径上回查声明。

        Controller 用此把 transformer 输入 (``tool_id + declaration_type``) 还原成
        ``LoginForwardDeclaration``, 不进 controller 私有 _list_provider_declarations。
        返回 ``None`` 时由调用方译 ``DeclarationNotFoundError`` → 400 invalid_input。

        ``trigger`` 形参仅承载调用方语义 (声明源本身只依赖 app, 不依赖 trigger);
        ``runtime_role`` 缺省 PREVIEW (trigger 面板), service_api 面板传 PUBLISHED。
        """
        providers = OfflineLoginBindingService._list_provider_declarations(
            session, tenant_id=tenant_id, app=app, desired_config_loader=None, runtime_role=runtime_role
        )
        target_source = "x-login-forward" if declaration_type == "forward" else "x-login-exchange"
        for provider in providers:
            if provider.provider_id != tool_id:
                continue
            for decl in provider.declarations:
                if decl.source == target_source:
                    return decl
        return None

    @staticmethod
    def load_exchange_url(
        *,
        tenant_id: str,
        app: App,
        trigger: AppTrigger | None = None,
        tool_id: str,
        runtime_role: RuntimeRole | None = None,
        session: Session,
    ) -> str:
        """从 schema 中拼出 ``x-login-exchange`` 完整地址 (``servers[0].url + decl.path``)。

        与 ``http_surface._attach_login_forward_context`` 的拼接规则保持一致。
        找不到 exchange 声明或 servers 配置缺失时返回空串。
        """
        providers = OfflineLoginBindingService._list_provider_declarations(
            session, tenant_id=tenant_id, app=app, desired_config_loader=None, runtime_role=runtime_role
        )
        for provider in providers:
            if provider.provider_id != tool_id:
                continue
            for decl in provider.declarations:
                if decl.source != "x-login-exchange" or not decl.path:
                    continue
                servers = provider.root.get("servers") or []
                base = str(servers[0].get("url", "") or "") if servers and isinstance(servers[0], dict) else ""
                if not base:
                    return ""
                return base.rstrip("/") + "/" + decl.path.lstrip("/")
        return ""

    @staticmethod
    def find_tool_id_by_domain(
        *,
        tenant_id: str,
        app: App,
        trigger: AppTrigger | None = None,
        registered_domain_value: str,
        runtime_role: RuntimeRole | None = None,
        session: Session,
    ) -> str | None:
        """recapture 反查: 按 ``registered_domain`` 找到当初声明该域的 ``tool_id``。"""
        providers = OfflineLoginBindingService._list_provider_declarations(
            session, tenant_id=tenant_id, app=app, desired_config_loader=None, runtime_role=runtime_role
        )
        for provider in providers:
            rd = _extract_registered_domain(provider.root)
            if rd == registered_domain_value:
                return provider.provider_id
        return None

    # ─────── 内部 helpers ───────

    @staticmethod
    def _find_binding_by_domain(
        session: Session,
        *,
        tenant_id: str,
        scope_type: OfflineLoginBindingScope,
        scope_id: str,
        registered_domain_value: str,
    ) -> OfflineLoginBinding | None:
        return session.scalar(
            select(OfflineLoginBinding).where(
                OfflineLoginBinding.tenant_id == tenant_id,
                OfflineLoginBinding.scope_type == scope_type,
                OfflineLoginBinding.scope_id == scope_id,
                OfflineLoginBinding.registered_domain == registered_domain_value,
            )
        )

    @staticmethod
    def _list_provider_declarations(
        session: Session,
        *,
        tenant_id: str,
        app: App,
        desired_config_loader: Callable[..., Any] | None,
        runtime_role: RuntimeRole | None = None,
    ) -> list[_ProviderDeclarations]:
        """按 app_id 反查 Agent, 从指定 role 的 config 拉 dify_tools 中的 api provider_id,
        逐 provider 读 schema + parse_login_forward。单 schema 失败行级 tolerate (契约 §4.2)。

        role 参数化 (M2 / TRD §6): 缺省 ``PREVIEW``(trigger 面板, 与 M1 一致);
        service_api 面板由 controller 显式传 ``PUBLISHED``(脱机运行消费的就是发布态配置)。
        """
        loader = desired_config_loader or load_desired_config
        agent = session.scalar(
            select(Agent).where(
                Agent.tenant_id == tenant_id,
                Agent.app_id == app.id,
            )
        )
        if agent is None:
            return []
        desired = loader(session, tenant_id=tenant_id, agent=agent, runtime_role=runtime_role or RuntimeRole.PREVIEW)
        if desired is None:
            return []
        tools = (desired.config_dict or {}).get("tools") or {}
        dify_tools = tools.get("dify_tools") or []
        providers: list[_ProviderDeclarations] = []
        for idx, tool in enumerate(dify_tools):
            if not isinstance(tool, dict):
                continue
            if tool.get("provider_type") != "api":
                continue
            provider_id = str(tool.get("provider_id") or "")
            if not provider_id:
                continue
            try:
                row = session.execute(
                    select(ApiToolProvider.id, ApiToolProvider.name, ApiToolProvider.schema).where(
                        ApiToolProvider.tenant_id == tenant_id,
                        ApiToolProvider.id == provider_id,
                    )
                ).one_or_none()
                if row is None:
                    continue
                _id, name, schema_yaml = row
                if not schema_yaml:
                    continue
                from yaml import safe_load

                root = safe_load(schema_yaml)
                if not isinstance(root, dict):
                    continue
                declarations = parse_login_forward(root)
                if not declarations:
                    continue
                providers.append(
                    _ProviderDeclarations(
                        provider_id=str(_id),
                        tool_title=str(name or _id),
                        tool_index=idx,
                        root=root,
                        declarations=declarations,
                    )
                )
            except Exception:
                logger.warning(
                    "offline_login_binding eligibility schema parse failed tenant_id=%s provider_id=%s",
                    tenant_id,
                    provider_id,
                )
                continue
        return providers


# ─────── bulk_authorize 模块级私有函数 (TRD §5.3-§5.5 / §9 v2) ───────


def _validate_bulk_items(items: Sequence[BulkAuthorizeItem]) -> None:
    """items 全量防御校验 (契约 §12.2, 在捕获与 eligibility 展开**之前**抛出):

    1. scope ∈ {SERVICE_API, TRIGGER} — 决策 1: ``scope='app'`` 永不接受;
    2. policy × custom_days 联合校验 (Pydantic 做范围与形状, 联合规则刻意留在
       service 层 — 契约要求不一致时返回 400 ``invalid_policy`` 而非
       ``invalid_param``); 校验失败抛 ``BulkConfigInvalidPolicyError``;
    3. 去重键 ``(scope_type, scope_id, tool_id, registered_domain)`` 唯一;
       重复抛 ``BulkItemsDuplicateError``。
    """
    seen: set[tuple[OfflineLoginBindingScope, str, str, str]] = set()
    for item in items:
        if item.scope_type not in (OfflineLoginBindingScope.SERVICE_API, OfflineLoginBindingScope.TRIGGER):
            raise BulkItemNotEligibleError(f"unsupported scope_type: {item.scope_type.value}")
        validate_policy_consistency(user_expires_policy=item.user_expires_policy, custom_days=item.custom_days)
        key = (item.scope_type, item.scope_id, item.tool_id, item.registered_domain)
        if key in seen:
            raise BulkItemsDuplicateError(
                f"duplicate bulk item: {item.scope_type.value}/{item.scope_id}/{item.tool_id}/{item.registered_domain}"
            )
        seen.add(key)


def _resolve_bulk_items(
    *,
    items: Sequence[BulkAuthorizeItem],
    rows_by_key: dict[tuple[OfflineLoginBindingScope, str, str, str], _BulkRowInput],
) -> list[tuple[_BulkRowInput, BulkAuthorizeItem]]:
    """items → eligibility 行解析 (契约 §12.2): 定位字段必须命中当前展开的
    eligibility 行且 ``declaration_type`` 一致 — scope/tool/域归属不在 payload
    里二次信任,只与真实展开结果比对;未命中 (前端快照过期 / scope 越权 /
    声明已移除) 抛 ``BulkItemNotEligibleError`` (controller 翻 400 ``invalid_param``)。
    """
    resolved: list[tuple[_BulkRowInput, BulkAuthorizeItem]] = []
    for item in items:
        row = rows_by_key.get((item.scope_type, item.scope_id, item.tool_id, item.registered_domain))
        if row is None:
            raise BulkItemNotEligibleError(
                f"no eligible row for {item.scope_type.value}/{item.scope_id}/{item.tool_id}/{item.registered_domain}"
            )
        if row.declaration_type != item.declaration_type:
            raise BulkItemNotEligibleError(
                f"declaration_type drift for {item.tool_id}/{item.registered_domain}: "
                f"payload={item.declaration_type} eligibility={row.declaration_type}"
            )
        resolved.append((row, item))
    return resolved


def _list_eligibility_all_scopes(
    *,
    tenant_id: str,
    app: App,
    cookies: Mapping[str, str],
    session: Session,
    desired_config_loader: Callable[..., Any] | None = None,
    scope_filter: OfflineLoginBindingScope | None = None,
) -> list[_BulkRowInput]:
    """展开该 App 全部应重捕获的 (scope, domain) 行 (TRD §5.3):

    - service_api 一份 (``scope_id=app.id``, ``runtime_role=PUBLISHED``);
    - 每个 ``AppTrigger`` 一份 (``runtime_role`` 缺省 PREVIEW, 与 trigger 面板一致)。

    ``scope_type='app'`` 显式不计 (ADR 决策 1)。行序 = service_api 先行, 后按
    trigger PG 查询序 — 纯展示序, 无业务语义。``scope_filter`` 非 None 时只
    展开该 scope 段 (v3.5 按 scope 一键授权, 避免无关段的 schema 解析开销)。
    """
    rows: list[_BulkRowInput] = []

    def _collect(
        eligibility: list[EligibilityRow],
        *,
        scope_type: OfflineLoginBindingScope,
        scope_id: str,
        trigger: AppTrigger | None,
        runtime_role: RuntimeRole | None,
    ) -> None:
        for er in eligibility:
            rows.append(
                _BulkRowInput(
                    scope_type=scope_type,
                    scope_id=scope_id,
                    trigger=trigger,
                    runtime_role=runtime_role,
                    tool_id=er.tool_id,
                    tool_title=er.tool_title,
                    registered_domain=er.registered_domain,
                    declaration_type=er.declaration_type,
                    cookie_name=er.cookie_name,
                    current_binding=er.current_binding,
                )
            )

    service_api_scope_id = str(app.id)
    if scope_filter in (None, OfflineLoginBindingScope.SERVICE_API):
        _collect(
            OfflineLoginBindingService.list_eligibility(
                tenant_id=tenant_id,
                app=app,
                scope_type=OfflineLoginBindingScope.SERVICE_API,
                scope_id=service_api_scope_id,
                runtime_role=RuntimeRole.PUBLISHED,
                session=session,
                desired_config_loader=desired_config_loader,
                request_cookies=dict(cookies),
            ),
            scope_type=OfflineLoginBindingScope.SERVICE_API,
            scope_id=service_api_scope_id,
            trigger=None,
            runtime_role=RuntimeRole.PUBLISHED,
        )

    if scope_filter in (None, OfflineLoginBindingScope.TRIGGER):
        triggers = (
            session.execute(select(AppTrigger).where(AppTrigger.tenant_id == tenant_id, AppTrigger.app_id == app.id))
            .scalars()
            .all()
        )
        for trigger in triggers:
            _collect(
                OfflineLoginBindingService.list_eligibility(
                    tenant_id=tenant_id,
                    app=app,
                    trigger=trigger,
                    session=session,
                    desired_config_loader=desired_config_loader,
                    request_cookies=dict(cookies),
                ),
                scope_type=OfflineLoginBindingScope.TRIGGER,
                scope_id=trigger.id,
                trigger=trigger,
                runtime_role=None,
            )
    return rows


def _capture_row_safe(
    *,
    row: _BulkRowInput,
    app: App,
    tenant_id: str,
    account: Account,
    cookies: Mapping[str, str],
    policy: UserExpiresPolicy,
    custom_days: int | None,
    session: Session,
    perform_exchange_fn: Callable[..., bool] | None,
) -> BulkRowSuccess | BulkRowFailure:
    """单行捕获 + 失败映射 (TRD §5.4)。

    红线: **不**调用 ``session.rollback()`` / ``session.commit()`` — 行隔离靠
    ``session.begin_nested()`` SAVEPOINT, 异常出 with 即自动回退本行工作,
    其余行的 flush 在外层事务中不受影响, 由 controller 统一 commit。
    """
    metadata = {
        "tenant_id": tenant_id,
        "scope_type": row.scope_type.value,
        "scope_id": row.scope_id,
        "registered_domain": row.registered_domain,
    }

    def _fail(reason_code: str, message: str) -> BulkRowFailure:
        return BulkRowFailure(
            scope_type=row.scope_type,
            scope_id=row.scope_id,
            tool_id=row.tool_id,
            tool_title=row.tool_title,
            registered_domain=row.registered_domain,
            reason_code=reason_code,
            message=message,
        )

    def _succeed(binding: OfflineLoginBinding) -> BulkRowSuccess:
        return BulkRowSuccess(
            scope_type=row.scope_type,
            scope_id=row.scope_id,
            tool_id=row.tool_id,
            tool_title=row.tool_title,
            registered_domain=row.registered_domain,
            binding_id=binding.id,
            effective_expires_at=binding.effective_expires_at,
        )

    try:
        with session.begin_nested():
            binding = _capture_row_in_txn(
                row=row,
                app=app,
                tenant_id=tenant_id,
                account=account,
                cookies=cookies,
                policy=policy,
                custom_days=custom_days,
                session=session,
                perform_exchange_fn=perform_exchange_fn,
            )
        return _succeed(binding)
    except IntegrityError:
        # 并发安全网 (TRD §5.5 `retry_after_conflict`): 唯一约束兜底说明对手已写入
        # 该 (scope, domain) 行 — SAVEPOINT 已回退本行 INSERT, 重读既有行改走 recapture。
        # 正常 bulk 流程不进入此路径; recapture 对任意 status 行幂等原位 UPDATE。
        logger.warning(
            "offline_login_binding bulk row conflict, retry as recapture "
            "tenant_id=%(tenant_id)s scope_type=%(scope_type)s scope_id=%(scope_id)s "
            "registered_domain=%(registered_domain)s",
            metadata,
        )
        try:
            with session.begin_nested():
                binding = _capture_row_in_txn(
                    row=row,
                    app=app,
                    tenant_id=tenant_id,
                    account=account,
                    cookies=cookies,
                    policy=policy,
                    custom_days=custom_days,
                    session=session,
                    perform_exchange_fn=perform_exchange_fn,
                    retry_after_conflict=True,
                )
            return _succeed(binding)
        except Exception:
            logger.warning(
                "offline_login_binding bulk row conflict retry failed "
                "tenant_id=%(tenant_id)s scope_type=%(scope_type)s scope_id=%(scope_id)s "
                "registered_domain=%(registered_domain)s",
                metadata,
            )
            return _fail("internal_error", "retry after conflict failed")
    except MissingCookieError as exc:
        return _fail("missing_cookie", f"cookie {exc.cookie_name} not in request")
    except ToolSSRFError as exc:
        return _fail("ssrf_blocked", str(exc))
    except ToolInvokeError as exc:
        message = str(exc)
        lowered = message.lower()
        if any(token in lowered for token in ("401", "403", "unauthor", "forbidden", "状态码: 4")):
            return _fail("target_rejected", message)
        return _fail("target_unreachable", message)
    except OfflineLoginBindingError as exc:
        return _fail("internal_error", type(exc).__name__)
    except Exception as exc:
        logger.exception(
            "offline_login_binding bulk row unexpected error "
            "tenant_id=%(tenant_id)s scope_type=%(scope_type)s scope_id=%(scope_id)s "
            "registered_domain=%(registered_domain)s",
            metadata,
        )
        return _fail("internal_error", type(exc).__name__)


# exchange 行捕获层 (lifecycle ``_parse_captures``) 对无 Expires/Max-Age 的 session
# cookie 按 ``default_ttl_seconds`` 兜底。bulk (决策 10 v2.1, 用户确认) 与单行链路
# (缺陷修复 2026-11-06, login-binding-single-path-exchange-ttl-floor) 统一按用户
# policy 接线: follow_cookie 行以 1 天兜底 —— 自然寿命获取不到时给一个保守的短绑定,
# 行不因此失败;custom_days 行直接以用户天数为兜底, 用户显式指定的期望寿命不应被
# 1h 地板截断。三层 min (``_compute_effective_expires_at``) 语义不变, 目标站返回
# 真实 Expires 时优先级 1 胜出。
_EXCHANGE_SESSION_FALLBACK_TTL_SECONDS = 1 * 86400


def _exchange_session_fallback_ttl(policy: UserExpiresPolicy, custom_days: int | None) -> int:
    if policy == UserExpiresPolicy.CUSTOM_DAYS and custom_days and custom_days > 0:
        return custom_days * 86400
    return _EXCHANGE_SESSION_FALLBACK_TTL_SECONDS


def _apply_exchange_session_fallback(
    items: list[dict[str, Any]],
    item_expires_at: int,
    *,
    policy: UserExpiresPolicy,
    custom_days: int | None,
    now: int,
) -> int:
    """两步 confirm 的 session-cookie 兜底 (缺陷修复):

    exchange preview 不兜底暂存的 ``expires_at=0`` 原始项, 在 confirm 按选定 policy
    重写落库, 返回重算后的行级 ``item_expires_at`` (max)。无 0 项时原样返回。
    """
    if not any(int(c.get("expires_at") or 0) <= 0 for c in items):
        return item_expires_at
    fallback_ttl = _exchange_session_fallback_ttl(policy, custom_days)
    for c in items:
        if int(c.get("expires_at") or 0) <= 0:
            c["expires_at"] = now + fallback_ttl
    return max(int(c.get("expires_at") or 0) for c in items)


def _capture_row_in_txn(
    *,
    row: _BulkRowInput,
    app: App,
    tenant_id: str,
    account: Account,
    cookies: Mapping[str, str],
    policy: UserExpiresPolicy,
    custom_days: int | None,
    session: Session,
    perform_exchange_fn: Callable[..., bool] | None,
    retry_after_conflict: bool = False,
) -> OfflineLoginBinding:
    """单分行流 (TRD §5.5, 全函数在调用方的 begin_nested SAVEPOINT 内运行):

    - 分流 A — ``row.current_binding`` 非空 (**任意 status**, 含 revoked/expired):
      一律 ``recapture()`` 原位 UPDATE (决策 2, 无 idempotent 短路)。
    - 分流 B — 无行: ``capture_forward`` / ``capture_exchange`` 首捕获 INSERT。
    - ``retry_after_conflict=True``: IntegrityError 重试专用 — 先按 (scope, domain)
      重查并发对手可能已写入的既有行, 命中即转分流 A; 正常 bulk 流程不进入。
    """
    binding = row.current_binding
    if retry_after_conflict and binding is None:
        binding = OfflineLoginBindingService._find_binding_by_domain(
            session,
            tenant_id=tenant_id,
            scope_type=row.scope_type,
            scope_id=row.scope_id,
            registered_domain_value=row.registered_domain,
        )

    if binding is not None:
        # 分流 A: recapture。声明类型跟 binding.capture_source 对齐而非 row.declaration_type
        # (同一 (scope, domain) 声明可能被改过, 以既有行的来源事实为准)。
        declaration_type: Literal["forward", "exchange"] = (
            "forward" if binding.capture_source == CaptureSource.FORWARD else "exchange"
        )
        declaration = OfflineLoginBindingService.load_declaration(
            tenant_id=tenant_id,
            app=app,
            trigger=row.trigger,
            tool_id=row.tool_id,
            declaration_type=declaration_type,
            runtime_role=row.runtime_role,
            session=session,
        )
        if declaration is None:
            raise DeclarationNotFoundError(f"no x-login-{declaration_type} declaration for tool_id={row.tool_id}")
        # recapture 内部吞咽 OfflineLoginBindingError (含 MissingCookieError) 并返回原
        # binding — 那是单行端点的既有语义;bulk 的行级成败信号 (决策 3) 不能丢, 故在调用
        # 前按 recapture 自己的取值规则自检声明 cookie, 缺失即让 MissingCookieError 冒泡。
        if declaration.source_user_token_in != "cookie":
            raise MissingCookieError(cookie_name=declaration.source_user_token_name)
        if not cookies.get(declaration.source_user_token_name):
            raise MissingCookieError(cookie_name=declaration.source_user_token_name)
        exchange_url = ""
        if declaration_type == "exchange":
            exchange_url = OfflineLoginBindingService.load_exchange_url(
                tenant_id=tenant_id,
                app=app,
                trigger=row.trigger,
                tool_id=row.tool_id,
                runtime_role=row.runtime_role,
                session=session,
            )
        return OfflineLoginBindingService.recapture(
            tenant_id=tenant_id,
            binding=binding,
            declaration=declaration,
            request_cookies=dict(cookies),
            user_expires_policy=policy,
            custom_days=custom_days,
            exchange_url=exchange_url,
            exchange_method="post",
            default_ttl_seconds=(
                _exchange_session_fallback_ttl(policy, custom_days) if declaration_type == "exchange" else 0
            ),
            session=session,
            perform_exchange_fn=perform_exchange_fn,
        )

    # 分流 B: 首捕获。
    declaration = OfflineLoginBindingService.load_declaration(
        tenant_id=tenant_id,
        app=app,
        trigger=row.trigger,
        tool_id=row.tool_id,
        declaration_type=row.declaration_type,
        runtime_role=row.runtime_role,
        session=session,
    )
    if declaration is None:
        raise DeclarationNotFoundError(f"no x-login-{row.declaration_type} declaration for tool_id={row.tool_id}")
    if row.declaration_type == "forward":
        return OfflineLoginBindingService.capture_forward(
            tenant_id=tenant_id,
            app=app,
            account=account,
            declaration=declaration,
            registered_domain_value=row.registered_domain,
            request_cookies=dict(cookies),
            user_expires_policy=policy,
            scope_type=row.scope_type,
            scope_id=row.scope_id,
            custom_days=custom_days,
            session=session,
        )
    exchange_url = OfflineLoginBindingService.load_exchange_url(
        tenant_id=tenant_id,
        app=app,
        trigger=row.trigger,
        tool_id=row.tool_id,
        runtime_role=row.runtime_role,
        session=session,
    )
    return OfflineLoginBindingService.capture_exchange(
        tenant_id=tenant_id,
        app=app,
        account=account,
        declaration=declaration,
        registered_domain_value=row.registered_domain,
        user_expires_policy=policy,
        scope_type=row.scope_type,
        scope_id=row.scope_id,
        exchange_url=exchange_url,
        exchange_method="post",
        default_ttl_seconds=_exchange_session_fallback_ttl(policy, custom_days),
        request_cookies=dict(cookies),
        custom_days=custom_days,
        session=session,
        perform_exchange_fn=perform_exchange_fn,
    )


__all__ = [
    "BindingConflictError",
    "BindingNotFoundError",
    "BulkAuthorizeItem",
    "BulkAuthorizeResult",
    "BulkItemNotEligibleError",
    "BulkItemsDuplicateError",
    "BulkRowFailure",
    "BulkRowSuccess",
    "DeclarationNotFoundError",
    "EligibilityRow",
    "MissingCookieError",
    "OfflineLoginBindingError",
    "OfflineLoginBindingService",
    "PreviewNotFoundError",
]
