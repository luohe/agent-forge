"""触发器登录态绑定 — 运行时取用与 Redis 写入封装(后端 TRD §6 / §7.7)。

职责:
- ``prepare_for_run``: 三个 task 入口在调 ``SystemTriggeredSessionService.run()`` 之前
  调用, 把 (tenant, trigger) 下所有 active binding 解 KEK → 写两类 Redis 键:
    * ``run_binding:{tenant}:{session}`` (不加密, TTL ≤ 15min, 决策 8)
    * ``login_state:{tenant}:trigger:{trigger_id}:{domain}`` (AES-GCM 加密,
      IKM = HKDF(run_user_token, 平台盐), AAD = ``tenant\\0trigger:{trigger_id}\\0{domain}``,
      决策 7 命名空间隔离)
  同时刷新 ``binding.last_used_at = now``。

- ``cleanup_run_scoped_keys``: 保留的旧清理函数,**当前无调用方**(trigger-session-
  continuity 窄锁修订后,run-scoped Redis 键统一靠 TTL 自然过期,bridge 不再主动
  删键 —— 并发同 session 的多个 run 共享同一 binding,先收尾的 run 删键会让仍在
  排队的 run 拿不到注入)。如需恢复"立即失效"再接入调用;退出条件:确认无并发
  共享场景。

**日志安全约束(决策 8)**:
本模块 logger.X 不允许出现在 keyword 位置 ``items / cookie_value / wrapped_capture /
kek / user_token / run_user_token`` 关键词,只允许结构化 metadata(tenant_id /
trigger_id / binding_id / session_id / *_at epoch 秒 / action)。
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
from core.tools.utils.trigger_login_crypto import build_aad, derive_kek, open_capture
from extensions.ext_redis import redis_client
from extensions.redis_names import serialize_redis_name_arg
from libs.datetime_utils import naive_utc_now
from models.account import Account, AccountStatus
from models.trigger_login_binding import (
    TriggerLoginBinding,
    TriggerLoginBindingStatus,
)

logger = logging.getLogger(__name__)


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
      task 入口可仅用 ok 判定"这个 run 至少有一个 domain 可登录"。
    - ``run_user_token``: 单 binding 成功时为该 binding 派生的一次性 token; 多 binding
      场景下每个 binding 各自有 token, 此字段返回最近一次成功值(供调用方写入审计),
     调用方不应把它当 sign-in credential 透传给外部。
    - ``rejected_reason``: 所有 binding 均不可用且数量 ≥ 1 时, 首个 rejected reason;
      用于 task 入口写 ``workflow_trigger_logs.metadata.login_binding_inject``。
    """

    ok: bool
    active_count: int
    skipped: list[SkippedBinding] = field(default_factory=list)
    run_user_token: str | None = None
    rejected_reason: str | None = None


# ─────── Redis 键构造(决策 7)───────


def _trigger_run_user_id(trigger_id: str) -> str:
    """trigger 态 login_state 写的 user 段, ``trigger:{trigger_id}``。

    与真实 web 用户 UUID 在字符串层面天然隔离, AAD 第二组分从 ``user:{user_id}``
    变成 ``trigger:{trigger_id}``(决策 7)。
    """
    return f"trigger:{trigger_id}"


def write_trigger_login_state(
    *,
    tenant_id: str,
    trigger_id: str,
    registered_domain_value: str,
    run_user_token: str,
    items: list[dict[str, Any]],
    ttl_seconds: int,
    crypto: LoginForwardCrypto | None = None,
) -> None:
    """写 ``login_state:{tenant}:trigger:{trigger_id}:{domain}`` Redis 键(TRD §7.7)。

    - 复用 ``LoginForwardCrypto`` 既有 HKDF / AES-GCM 工具(ikm = run_user_token,
      平台盐相同, AAD 由 ``tenant + user_id + domain_key`` 三元组构造,
      其中 ``user_id = "trigger:{trigger_id}"`` 即触发器态命名空间)。
    - 索引调用 ``login_forward_store.write_login_state`` 完成, user 段已带前缀。
    - 不直接调 ``redis_client.set``,让 ``write_login_state`` 同步维护索引键。
    """
    crypto = crypto or LoginForwardCrypto()
    user_id_segment = _trigger_run_user_id(trigger_id)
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
    trigger_id: str,
    session_id: str,
    session: Session | None = None,
    crypto: LoginForwardCrypto | None = None,
) -> PrepareResult:
    """task 入口注入(后端 TRD §6, 决策 3 R2):

    - 拉 ``(tenant, trigger)`` 下所有 binding (含非 active, 走 skipped 报告语义)。
    - 单 binding 校验 ``status=active AND effective_expires_at > now AND account.status=ACTIVE``;
      不通过记入 ``skipped`` 并继续下一个 binding, 不阻断其他 (契约 §7.2 + 任务邮件拒单语义)。
    - PG ``SELECT ... FOR UPDATE`` 行级锁, 防并发 worker 同时解 KEK。
    - 解 KEK → 生成 ``run_user_token = secrets.token_urlsafe(32)`` → 写两类 Redis 键。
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
                select(TriggerLoginBinding).where(
                    TriggerLoginBinding.tenant_id == tenant_id,
                    TriggerLoginBinding.trigger_id == trigger_id,
                )
            ).all()
        )
        if not bindings:
            return PrepareResult(ok=False, active_count=0, skipped=[], rejected_reason=None)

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

        for binding in bindings:
            # ── 1) 状态机校验(决策 3 双保险判活, TRD §6)──
            if binding.status == TriggerLoginBindingStatus.REVOKED:
                skipped.append(SkippedBinding(binding.id, binding.registered_domain, "revoked"))
                continue
            if binding.status == TriggerLoginBindingStatus.EXPIRED or int(binding.effective_expires_at) <= now:
                skipped.append(SkippedBinding(binding.id, binding.registered_domain, "expired"))
                continue
            account = sess.get(Account, binding.account_id)
            if account is None or account.status != AccountStatus.ACTIVE:
                skipped.append(SkippedBinding(binding.id, binding.registered_domain, "account_inactive"))
                continue

            # ── 2) 行级锁(for UPDATE), 防多 worker 同时解 KEK ──
            locked = sess.scalar(
                select(TriggerLoginBinding).where(TriggerLoginBinding.id == binding.id).with_for_update()
            )
            if locked is None:
                skipped.append(SkippedBinding(binding.id, binding.registered_domain, "decrypt_failed"))
                continue

            # ── 3) KEK 解封 ──
            kek = derive_kek(
                locked.tenant_id, trigger_id, locked.registered_domain, version=locked.tenant_capture_version
            )
            aad = build_aad(
                locked.tenant_id, trigger_id, locked.registered_domain, version=locked.tenant_capture_version
            )
            try:
                items = open_capture(kek, locked.wrapped_capture, aad=aad)
            except (InvalidTag, ValueError):
                skipped.append(SkippedBinding(locked.id, locked.registered_domain, "decrypt_failed"))
                logger.warning(
                    "trigger_login_binding decrypt failed tenant_id=%s trigger_id=%s binding_id=%s",
                    tenant_id,
                    trigger_id,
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

            # login_state 加密键仍按 domain 拆开写(命名空间 ``trigger:{trigger_id}`` 决策 7);
            # 加密 IKM 与 run_binding 共享 run_user_token,保证 agent_node 拿一个 token
            # 能解开所有域的 login_state。
            write_trigger_login_state(
                tenant_id=tenant_id,
                trigger_id=trigger_id,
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
                "trigger_login_binding injected "
                "tenant_id=%s trigger_id=%s binding_id=%s session_id=%s registered_domain=%s ttl_seconds=%s",
                tenant_id,
                trigger_id,
                locked.id,
                session_id,
                locked.registered_domain,
                binding_ttl,
            )

        # ── 循环外统一一次写 run_binding,items_by_domain 聚合本 run 全部注入域 ──
        # reader 侧 (http_surface) 读路径与原状完全一致;value 多了 binding_ids 列表
        # (取代 per-binding binding_id 单值),向后兼容(老 reader 不读该字段)。
        if active_count > 0:
            _write_trigger_run_binding(
                tenant_id=tenant_id,
                session_id=session_id,
                user_token=run_user_token,
                items_by_domain=items_by_domain_acc,
                binding_ids=injected_binding_ids,
                trigger_id=trigger_id,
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


def _write_trigger_run_binding(
    *,
    tenant_id: str,
    session_id: str,
    user_token: str,
    items_by_domain: dict[str, list[dict[str, Any]]],
    binding_ids: list[str],
    trigger_id: str,
    ttl_seconds: int,
) -> None:
    """写 ``run_binding:{tenant}:{session}`` 触发器态 JSON value。

    ``login_forward_store.write_run_binding`` 的签名为 web 入口 (``user_token + cookies +
    instance_id/generation``),不接纳 ``items_by_domain`` 与 ``source / binding_ids /
    trigger_id`` 字段。触发器态 value 形态见契约 §7.2(决策 7 R2 修订后):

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

    与 web 入口写入的 value 完全向前兼容 — ``cookies`` 字段保留(空 dict),
    reader(``login_forward_store.read_run_binding``) 解析路径不变。多 binding 合并
    后 ``items_by_domain`` 含本 run 全部注入域(决策 7 R2 修订:同 run 共享
    run_user_token,一次写入;不再 per-binding 覆盖)。
    """
    value: dict[str, Any] = {
        "user_token": user_token,
        "cookies": {},
        "items_by_domain": items_by_domain,
        "source": "trigger_login_binding",
        "binding_ids": binding_ids,
        "trigger_id": trigger_id,
    }
    ttl = (
        min(ttl_seconds, login_forward_store.RUN_BINDING_MAX_TTL_SECONDS)
        if ttl_seconds > 0
        else login_forward_store.RUN_BINDING_MAX_TTL_SECONDS
    )
    key = str(serialize_redis_name_arg(f"{login_forward_store.RUN_BINDING_KEY}:{tenant_id}:{session_id}"))
    redis_client.set(key, json.dumps(value), ex=ttl)


# ─────── cleanup_run_scoped_keys ───────


def cleanup_run_scoped_keys(
    *,
    tenant_id: str,
    trigger_id: str,
    session_id: str,
) -> None:
    """run 结束 / session 终止收口。

    - 删 ``run_binding:{tenant}:{session}``。
    - 用 ``read_login_state_domains(tenant, "trigger:{trigger_id}")`` 找域,
      逐 domain 调 ``delete_login_state`` 清触发器态键(并同步索引)。
    """
    login_forward_store.delete_run_binding(tenant_id, session_id)
    user_id_segment = _trigger_run_user_id(trigger_id)
    for domain in login_forward_store.read_login_state_domains(tenant_id, user_id_segment):
        login_forward_store.delete_login_state(tenant_id, user_id_segment, domain)
    logger.info(
        "trigger_login_binding cleanup tenant_id=%s trigger_id=%s session_id=%s",
        tenant_id,
        trigger_id,
        session_id,
    )


__all__ = [
    "PrepareResult",
    "SkippedBinding",
    "cleanup_run_scoped_keys",
    "prepare_for_run",
    "write_trigger_login_state",
]
