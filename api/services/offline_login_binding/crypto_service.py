"""脱机登录态绑定 — 运行时取用与 Redis 写入封装。

由 trigger 版泛化而来(service-api-login-binding, ADR 决策 2/4/5):
查询谓词由 ``trigger_id`` 等值改写为 ``scope_type + scope_id`` 判别,
其余流程与 trigger 现网语义保持一致(存量 trigger 零行为变更)。

职责:
- ``prepare_for_run``: 脱机入口(trigger task / Service API run)在执行前调用,
  把 (tenant, scope) 下所有 active binding 解 KEK → 写两类 Redis 键:
    * ``run_binding:{tenant}:{session}`` (不加密, TTL ≤ 15min, 决策 8)
    * ``login_state:{tenant}:<user 段>:{domain}`` (AES-GCM 加密,
      IKM = HKDF(run_user_token, 平台盐), user 段按运行入口命名空间:
      trigger → ``trigger:{trigger_id}``;service_api → ``service_api:{app_id}:{session_id}``)
  同时刷新 ``binding.last_used_at = now``。

- 键生命周期 = **TTL-only**:run-scoped Redis 键统一靠 TTL 自然过期,
  不在任何路径主动删键(Service API streaming 断连时点不可知;
  主动删键会抽走仍在跑的 run 的注入,ADR 决策 4)。

**日志安全约束(决策 8)**:
本模块 logger.X 不允许出现在 keyword 位置 ``items / cookie_value / wrapped_capture /
kek / user_token / run_user_token`` 关键词,只允许结构化 metadata(tenant_id /
scope_type / scope_id / binding_id / session_id / *_at epoch 秒 / action)。
"""

from __future__ import annotations

import json
import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Literal

from cryptography.exceptions import InvalidTag
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.db.session_factory import session_factory
from core.tools.utils import login_forward_store
from core.tools.utils.login_forward_crypto import LoginForwardCrypto
from core.tools.utils.offline_login_crypto import build_aad, derive_kek, open_capture
from extensions.ext_redis import redis_client
from extensions.redis_names import serialize_redis_name_arg
from libs.datetime_utils import naive_utc_now
from models.account import Account, AccountStatus
from models.offline_login_binding import (
    OfflineLoginBinding,
    OfflineLoginBindingScope,
    OfflineLoginBindingStatus,
)

logger = logging.getLogger(__name__)

#: prepare_for_run 接受的 scope 判别(取值即 PG scope_type 列合法值)。
ScopeType = OfflineLoginBindingScope


# ─────── 结果类型 ───────


@dataclass
class SkippedBinding:
    binding_id: str
    registered_domain: str
    reason: Literal["revoked", "expired", "account_inactive", "decrypt_failed", "injected_into_other"]


@dataclass
class PrepareResult:
    """``prepare_for_run`` 统一返回。

    - ``ok`` 字段: 是否有任一 binding 成功注入(等价于 ``active_count > 0``);
      调用方可仅用 ok 判定"这个 run 至少有一个 domain 可登录"。
    - ``run_user_token``: 单 binding 成功时为该 binding 派生的一次性 token; 多 binding
      场景下每个 binding 各自有 token, 此字段返回最近一次成功值(供调用方写入审计),
     调用方不应把它当 sign-in credential 透传给外部。
    - ``rejected_reason``: 所有 binding 均不可用且数量 ≥ 1 时, 首个 rejected reason;
      用于调用方写 ``workflow_trigger_logs.metadata.login_binding_inject``。
    - ``idempotent``: M3 (TRD service-api §7) — 命中幂等短路时为 True: run_binding
      存在且未过期且 ``items_by_domain`` 键集合与本次判活域集合一致, 本次仅 EXPIRE
      两类键并复用 token, 不解 KEK 不重写。
    """

    ok: bool
    active_count: int
    skipped: list[SkippedBinding] = field(default_factory=list)
    run_user_token: str | None = None
    rejected_reason: str | None = None
    idempotent: bool = False


# ─────── Redis 键构造(决策 5:命名空间跟随运行入口,不跟随 binding scope)───────


def _run_user_id_segment(scope_type: ScopeType, scope_id: str, session_id: str) -> str:
    """login_state 写的 user 段(决策 5,与真实 web 用户 UUID 在字符串层面天然隔离)。

    - ``trigger`` → ``trigger:{scope_id}``(与现网 ``trigger:{trigger_id}`` 逐字节一致)
    - ``service_api`` → ``service_api:{scope_id}:{session_id}``(session 级隔离,
      同 app 并发 run 互不互踩;trigger 的 PG advisory lock 方案在此不适用)
    """
    if scope_type == OfflineLoginBindingScope.SERVICE_API:
        return f"service_api:{scope_id}:{session_id}"
    return f"trigger:{scope_id}"


def write_offline_login_state(
    *,
    tenant_id: str,
    user_id_segment: str,
    registered_domain_value: str,
    run_user_token: str,
    items: list[dict[str, Any]],
    ttl_seconds: int,
    crypto: LoginForwardCrypto | None = None,
) -> None:
    """写 ``login_state:{tenant}:<user 段>:{domain}`` Redis 键(原 write_trigger_login_state 泛化)。

    - 复用 ``LoginForwardCrypto`` 既有 HKDF / AES-GCM 工具(ikm = run_user_token,
      平台盐相同, AAD 由 ``tenant + user_id + domain_key`` 三元组构造,
      ``user_id`` 即脱机入口态命名空间段)。
    - 索引调用 ``login_forward_store.write_login_state`` 完成。
    - 不直接调 ``redis_client.set``,让 ``write_login_state`` 同步维护索引键。
    """
    crypto = crypto or LoginForwardCrypto()
    state = {
        "user_token_digest": crypto.user_token_digest(
            run_user_token, tenant_id, user_id_segment, registered_domain_value
        ).hex(),
        "cookies": [c for c in items if c.get("kind") == "cookie"],
        "headers": [h for h in items if h.get("kind") == "header"],
        "updated_at": int(time.time()),
    }
    ciphertext = crypto.encrypt(
        json.dumps(state).encode("utf-8"), tenant_id, user_id_segment, registered_domain_value, run_user_token
    )
    login_forward_store.write_login_state(tenant_id, user_id_segment, registered_domain_value, ciphertext, ttl_seconds)


# ─────── prepare_for_run ───────


def prepare_for_run(
    *,
    tenant_id: str,
    scope_type: ScopeType,
    scope_id: str,
    session_id: str,
    session: Session | None = None,
    crypto: LoginForwardCrypto | None = None,
) -> PrepareResult:
    """脱机入口注入(决策 3 R2;scope 泛化 = service-api ADR 决策 2/4):

    - 拉 ``(tenant, scope_type, scope_id)`` 下所有 binding (含非 active, 走 skipped 报告语义)。
      **无 union**:每个 run 只查自己入口的 scope(决策 1,与既有 trigger 查询形态同构)。
    - 单 binding 校验 ``status=active AND effective_expires_at > now AND account.status=ACTIVE``;
      不通过记入 ``skipped`` 并继续下一个 binding, 不阻断其他。
    - PG ``SELECT ... FOR UPDATE`` 行级锁, 防并发 worker 同时解 KEK。
    - KEK/AAD 第二段一律用**行内** ``locked.scope_id``(ADR 决策 2 迁移约束);
      入参 ``scope_id`` 只用于 WHERE。
    - 生成 ``run_user_token = secrets.token_urlsafe(32)`` → 写两类 Redis 键。
    - 更新 ``binding.last_used_at = now``, **不**改 binding 状态机(status/effective/revoked_*)。

    所有 binding 均不可用 → ``PrepareResult(ok=False, active_count=0, rejected_reason=<首因>)``。
    """
    own_session = session is None
    if own_session:
        sess_ctx = session_factory.create_session()
        sess: Session = sess_ctx
    else:
        sess_ctx = None
        sess = session  # type: ignore[assignment]

    try:
        bindings = list(
            sess.scalars(
                select(OfflineLoginBinding).where(
                    OfflineLoginBinding.tenant_id == tenant_id,
                    OfflineLoginBinding.scope_type == scope_type,
                    OfflineLoginBinding.scope_id == scope_id,
                )
            ).all()
        )
        if not bindings:
            return PrepareResult(ok=False, active_count=0, skipped=[], rejected_reason=None)

        # ── M3 幂等短路(仅 service_api; trigger 由 advisory lock 串行化、语义不变)──
        if scope_type == OfflineLoginBindingScope.SERVICE_API:
            reused = _try_reuse_run_binding(
                sess,
                tenant_id=tenant_id,
                scope_id=scope_id,
                session_id=session_id,
                bindings=bindings,
            )
            if reused is not None:
                sess.commit()
                return reused

        crypto = crypto or LoginForwardCrypto()
        now = int(time.time())
        skipped: list[SkippedBinding] = []
        active_count = 0

        # 多 binding 共享同一 run_user_token(决策 7 R2 修订):
        # 原实现 per-binding 各生成一份,run_binding 后期循环覆盖前
        # 期值、agent_node 拿到的 token 只能解开 last binding 的
        # login_state,其他域 evict token_mismatch。
        # 同 run 共享一个 token 后:
        #   - 一次写 run_binding, items_by_domain 聚合多域
        #   - 所有 login_state 用同一个 token 加密
        #   - agent_node 只对 一次 token 可对账所有域
        run_user_token = secrets.token_urlsafe(32)
        items_by_domain_acc: dict[str, list[dict[str, Any]]] = {}
        injected_binding_ids: list[str] = []
        injected_ttl_seconds = 0
        user_id_segment = _run_user_id_segment(scope_type, scope_id, session_id)

        for binding in bindings:
            # ── 1) 状态机校验(决策 3 双保险判活)──
            if binding.status == OfflineLoginBindingStatus.REVOKED:
                skipped.append(SkippedBinding(binding.id, binding.registered_domain, "revoked"))
                continue
            if binding.status == OfflineLoginBindingStatus.EXPIRED or int(binding.effective_expires_at) <= now:
                skipped.append(SkippedBinding(binding.id, binding.registered_domain, "expired"))
                continue
            account = sess.get(Account, binding.account_id)
            if account is None or account.status != AccountStatus.ACTIVE:
                skipped.append(SkippedBinding(binding.id, binding.registered_domain, "account_inactive"))
                continue

            # ── 2) 行级锁(for UPDATE), 防多 worker 同时解 KEK ──
            locked = sess.scalar(
                select(OfflineLoginBinding).where(OfflineLoginBinding.id == binding.id).with_for_update()
            )
            if locked is None:
                skipped.append(SkippedBinding(binding.id, binding.registered_domain, "decrypt_failed"))
                continue

            # ── 3) KEK 解封(推导一律用行内 locked.scope_id,ADR 决策 2 迁移约束)──
            kek = derive_kek(
                locked.tenant_id, locked.scope_id, locked.registered_domain, version=locked.tenant_capture_version
            )
            aad = build_aad(
                locked.tenant_id, locked.scope_id, locked.registered_domain, version=locked.tenant_capture_version
            )
            try:
                items = open_capture(kek, locked.wrapped_capture, aad=aad)
            except (InvalidTag, ValueError):
                skipped.append(SkippedBinding(locked.id, locked.registered_domain, "decrypt_failed"))
                logger.warning(
                    "offline_login_binding decrypt failed tenant_id=%s scope_type=%s scope_id=%s binding_id=%s",
                    tenant_id,
                    str(scope_type),
                    locked.scope_id,
                    locked.id,
                )
                continue

            # ── 4) 计算本 binding 的 ttl,聚合 items,写 per-domain login_state ──
            # 决策 7 R2 修订:run_user_token 在 for 外生成,整个 run 共享;
            # run_binding 不再 per-binding 覆盖,聚合 items_by_domain 后循环外统一一次写。
            binding_ttl = max(
                60, min(login_forward_store.RUN_BINDING_MAX_TTL_SECONDS, int(locked.effective_expires_at) - now)
            )
            items_by_domain_acc[locked.registered_domain] = items
            injected_binding_ids.append(str(locked.id))
            injected_ttl_seconds = max(injected_ttl_seconds, binding_ttl)

            # login_state 加密键仍按 domain 拆开写(命名空间决策 5);
            # 加密 IKM 与 run_binding 共享 run_user_token,保证 agent_node 拿一个 token
            # 能解开所有域的 login_state。
            write_offline_login_state(
                tenant_id=tenant_id,
                user_id_segment=user_id_segment,
                registered_domain_value=locked.registered_domain,
                run_user_token=run_user_token,
                items=items,
                ttl_seconds=binding_ttl,
                crypto=crypto,
            )

            # ── 5) 审计字段(不动状态机)──
            locked.last_used_at = naive_utc_now()
            sess.add(locked)
            active_count += 1
            logger.info(
                "offline_login_binding injected "
                "tenant_id=%s scope_type=%s scope_id=%s binding_id=%s session_id=%s "
                "registered_domain=%s ttl_seconds=%s",
                tenant_id,
                str(scope_type),
                locked.scope_id,
                locked.id,
                session_id,
                locked.registered_domain,
                binding_ttl,
            )

        # ── 循环外统一一次写 run_binding,items_by_domain 聚合本 run 全部注入域 ──
        # reader 侧 (http_surface) 读路径与原状完全一致;value 多了 binding_ids 列表
        # (取代 per-binding binding_id 单值),向后兼容(老 reader 不读该字段)。
        if active_count > 0:
            _write_offline_run_binding(
                tenant_id=tenant_id,
                session_id=session_id,
                user_token=run_user_token,
                items_by_domain=items_by_domain_acc,
                binding_ids=injected_binding_ids,
                scope_type=scope_type,
                scope_id=scope_id,
                ttl_seconds=injected_ttl_seconds,
            )

        sess.commit()
        rejected: str | None = skipped[0].reason if (active_count == 0 and skipped) else None
        return PrepareResult(
            ok=active_count > 0,
            active_count=active_count,
            skipped=skipped,
            run_user_token=run_user_token if active_count > 0 else None,
            rejected_reason=rejected,
        )
    finally:
        if own_session and sess_ctx is not None:
            sess_ctx.close()


def _try_reuse_run_binding(
    sess: Session,
    *,
    tenant_id: str,
    scope_id: str,
    session_id: str,
    bindings: list[OfflineLoginBinding],
) -> PrepareResult | None:
    """M3 幂等短路(TRD service-api §7,仅 service_api 入口调用):

    ``run_binding:{tenant}:{session}`` 存在且未过期(Redis TTL 内能读到即未过期)
    且归属本 scope 且 ``items_by_domain`` 键集合 == 本次判活通过的域集合 → 复用
    token, 仅 EXPIRE run_binding 与同命名空间全部 login_state 键 + 刷新
    ``last_used_at``, 不解 KEK、不重写任何键。

    任一条件不符返回 None, 调用方走全量注入路径。「判活」只含状态机检查
    (status / effective_expires_at / account)；任一 binding 判活失败直接返回
    None —— 域集合变化、skipped 报告与 binding 级修复都由全量路径负责。

    约定: TTL-only 语义下, 本函数不删任何旧键；判活失败或域集合漂移后,
    旧 run_binding / login_state 靠 ≤15min TTL 自然收口(ADR 决策 4)。
    """
    existing = login_forward_store.read_run_binding(tenant_id, session_id)
    if not existing or not existing.get("user_token"):
        return None
    if existing.get("source") != "service_api_login_binding" or existing.get("app_id") != scope_id:
        return None
    items_by_domain = existing.get("items_by_domain")
    if not isinstance(items_by_domain, dict) or not items_by_domain:
        return None

    now = int(time.time())
    eligible: list[OfflineLoginBinding] = []
    for binding in bindings:
        if binding.status != OfflineLoginBindingStatus.ACTIVE or int(binding.effective_expires_at) <= now:
            return None
        account = sess.get(Account, binding.account_id)
        if account is None or account.status != AccountStatus.ACTIVE:
            return None
        eligible.append(binding)

    if not eligible or set(items_by_domain.keys()) != {b.registered_domain for b in eligible}:
        return None

    user_id_segment = _run_user_id_segment(OfflineLoginBindingScope.SERVICE_API, scope_id, session_id)
    login_forward_store.refresh_run_binding(tenant_id, session_id)
    login_forward_store.refresh_login_states(tenant_id, user_id_segment)

    for binding in eligible:
        locked = sess.scalar(select(OfflineLoginBinding).where(OfflineLoginBinding.id == binding.id).with_for_update())
        if locked is not None:
            locked.last_used_at = naive_utc_now()
            sess.add(locked)

    logger.info(
        "offline_login_binding idempotent reuse tenant_id=%s scope_type=%s scope_id=%s session_id=%s domains=%d",
        tenant_id,
        str(OfflineLoginBindingScope.SERVICE_API),
        scope_id,
        session_id,
        len(eligible),
    )
    return PrepareResult(
        ok=True,
        active_count=len(eligible),
        skipped=[],
        run_user_token=str(existing["user_token"]),
        idempotent=True,
    )


def _write_offline_run_binding(
    *,
    tenant_id: str,
    session_id: str,
    user_token: str,
    items_by_domain: dict[str, list[dict[str, Any]]],
    binding_ids: list[str],
    scope_type: ScopeType,
    scope_id: str,
    ttl_seconds: int,
) -> None:
    """写 ``run_binding:{tenant}:{session}`` 脱机入口态 JSON value。

    ``login_forward_store.write_run_binding`` 的签名为 web 入口 (``user_token + cookies +
    instance_id/generation``),不接纳 ``items_by_domain`` 与 ``source / binding_ids``
    等字段。

    **trigger 态 value 与现网逐字节一致(跨进程带内契约, ADR 决策 2 护栏)**:

    ```json
    {
      "user_token": "<32-byte urlsafe token>",
      "items_by_domain": { "example.com": [ /* items */ ], "other.com": [ /* ... */ ] },
      "source": "trigger_login_binding",
      "binding_ids": ["<binding_uuid>", "<binding_uuid>", ...],
      "trigger_id": "<trigger_uuid>",
      "cookies": {}
    }
    ```

    service_api 态 value 另携 ``"source": "service_api_login_binding"`` + ``app_id`` +
    ``session_id``(ADR 决策 5,``http_surface`` source 分支据此映射命名空间)。

    ``cookies`` 字段保留(空 dict),reader(``login_forward_store.read_run_binding``)
    解析路径不变,完全向前兼容。多 binding 合并后 ``items_by_domain`` 含本 run 全部
    注入域(同 run 共享 run_user_token,一次写入;不再 per-binding 覆盖)。
    """
    value: dict[str, Any] = {
        "user_token": user_token,
        "cookies": {},
        "items_by_domain": items_by_domain,
        "binding_ids": binding_ids,
    }
    if scope_type == OfflineLoginBindingScope.SERVICE_API:
        value["source"] = "service_api_login_binding"
        value["app_id"] = scope_id
        value["session_id"] = session_id
    else:
        value["source"] = "trigger_login_binding"
        value["trigger_id"] = scope_id
    ttl = (
        min(ttl_seconds, login_forward_store.RUN_BINDING_MAX_TTL_SECONDS)
        if ttl_seconds > 0
        else login_forward_store.RUN_BINDING_MAX_TTL_SECONDS
    )
    key = str(serialize_redis_name_arg(f"{login_forward_store.RUN_BINDING_KEY}:{tenant_id}:{session_id}"))
    redis_client.set(key, json.dumps(value), ex=ttl)


__all__ = [
    "PrepareResult",
    "ScopeType",
    "SkippedBinding",
    "prepare_for_run",
    "write_offline_login_state",
]
