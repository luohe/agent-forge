"""登录态转发出站 — Redis 键模型与读写封装。

本模块是 PRD §7 / TRD §3 / 契约 §4 键模型的 Source of Truth（按 login-state-exchange-lifecycle）：

- 登录态数据键 ``login_state:{tenant}:{user}:{registered_domain}``：
  按 PSL 计算的注册域分桶，AES-256-GCM 密文。值含 user_token_digest、cookies、headers、
  updated_at；TTL = 该键内所有项 expires_at 中最早的时间戳。
- 登录态索引键 ``login_state_idx:{tenant}:{user}``：
  该用户持有的所有注册域列表（JSON 字符串数组）。出站时先读索引，命中再读数据键。
- 运行绑定键 ``run_binding:{tenant}:{session}``：跨进程短命键，值存本次运行
  userToken 原文（及同域直传 Cookie），上限 TTL ≤ 15 分钟。

所有键都是 Redis 跨进程键（发消息入口是 Flask 请求，工具回调是 aiohttp Node 进程），
复用 ``extensions.ext_redis.redis_client`` 与 ``serialize_redis_name_arg`` 前缀。
"""

import json
import time
from typing import Any

from extensions.ext_redis import redis_client
from extensions.redis_names import serialize_redis_name_arg

# 键名常量（逻辑名，落库时经 serialize_redis_name_arg 加 REDIS_KEY_PREFIX）
LOGIN_STATE_KEY = "login_state"
LOGIN_STATE_IDX_KEY = "login_state_idx"
RUN_BINDING_KEY = "run_binding"

# 运行键上限 TTL（秒），契约 §4.2 明确 ≤ 15 分钟兜底。
RUN_BINDING_MAX_TTL_SECONDS = 15 * 60

# 登录态键软上限（防呆）：单键 30 天，索引键 30 天。具体每项 TTL 由 expires_at 决定。
LOGIN_STATE_MAX_TTL_SECONDS = 30 * 24 * 60 * 60


# ─────── 键名构造 ───────


def _login_state_key(tenant_id: str, user_id: str, registered_domain: str) -> str:
    return str(serialize_redis_name_arg(f"{LOGIN_STATE_KEY}:{tenant_id}:{user_id}:{registered_domain}"))


def _login_state_idx_key(tenant_id: str, user_id: str) -> str:
    return str(serialize_redis_name_arg(f"{LOGIN_STATE_IDX_KEY}:{tenant_id}:{user_id}"))


def _run_binding_key(tenant_id: str, session_id: str) -> str:
    return str(serialize_redis_name_arg(f"{RUN_BINDING_KEY}:{tenant_id}:{session_id}"))


# ─────── 登录态数据键（per-domain）───────


def write_login_state(
    tenant_id: str,
    user_id: str,
    registered_domain: str,
    ciphertext: bytes,
    ttl_seconds: int,
) -> None:
    """写入 per-domain 登录态密文键，并同步索引。

    ``ciphertext`` 为 :func:`LoginForwardCrypto.encrypt` 的输出（二进制序列化字节）。
    Redis 原生支持二进制值，因此**直接存 bytes**：任何 ``decode`` 到 str 的中间形态
    都会被客户端的 UTF-8 编码重新改写（``0x80`` → ``0xC2 0x80``），使密文不可逆地
    损坏。``ttl_seconds`` 由调用方按 items.expires_at 最早值计算；本函数仅再加绝对
    上限防呆。
    """
    key = _login_state_key(tenant_id, user_id, registered_domain)
    ttl = min(ttl_seconds, LOGIN_STATE_MAX_TTL_SECONDS)
    if ttl <= 0:
        ttl = LOGIN_STATE_MAX_TTL_SECONDS
    redis_client.set(key, ciphertext, ex=ttl)
    _idx_add_domain(tenant_id, user_id, registered_domain)


def read_login_state(tenant_id: str, user_id: str, registered_domain: str) -> bytes | None:
    """读取 per-domain 登录态密文；无键返回 None。返回二进制供 :func:`decrypt` 使用。"""
    raw = redis_client.get(_login_state_key(tenant_id, user_id, registered_domain))
    if raw is None:
        return None
    if isinstance(raw, bytes):
        return raw
    if isinstance(raw, str):
        return raw.encode("latin-1")
    return None


def delete_login_state(tenant_id: str, user_id: str, registered_domain: str) -> None:
    """删除 per-domain 登录态密文键（userToken 变化时整键废弃），并同步索引。"""
    redis_client.delete(_login_state_key(tenant_id, user_id, registered_domain))
    _idx_remove_domain(tenant_id, user_id, registered_domain)


# ─────── 登录态索引键 ───────


def _idx_add_domain(tenant_id: str, user_id: str, registered_domain: str) -> None:
    """索引登记 domain：读-改-写（与单 user 并发粒度一致，锁优化后续）。"""
    key = _login_state_idx_key(tenant_id, user_id)
    existing = _idx_read(tenant_id, user_id) or []
    if registered_domain in existing:
        # 已存在：仅 TTL 刷新（防止先写的 domain 已到期而 idx 提前死亡）
        redis_client.expire(key, LOGIN_STATE_MAX_TTL_SECONDS)
        return
    existing.append(registered_domain)
    redis_client.set(key, json.dumps(existing), ex=LOGIN_STATE_MAX_TTL_SECONDS)


def _idx_remove_domain(tenant_id: str, user_id: str, registered_domain: str) -> None:
    key = _login_state_idx_key(tenant_id, user_id)
    existing = _idx_read(tenant_id, user_id)
    if not existing or registered_domain not in existing:
        return
    remaining = [d for d in existing if d != registered_domain]
    if remaining:
        redis_client.set(key, json.dumps(remaining), ex=LOGIN_STATE_MAX_TTL_SECONDS)
    else:
        redis_client.delete(key)


def _idx_read(tenant_id: str, user_id: str) -> list[str]:
    raw = redis_client.get(_login_state_idx_key(tenant_id, user_id))
    if raw is None:
        return []
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if isinstance(parsed, list):
            return [str(d) for d in parsed if isinstance(d, str)]
    return []


def read_login_state_domains(tenant_id: str, user_id: str) -> list[str]:
    """读索引：返回该 user 当前持有的所有 registered_domain 列表（顺序维持）。"""
    return _idx_read(tenant_id, user_id)


# ─────── 运行绑定键 ───────


def write_run_binding(
    tenant_id: str,
    session_id: str,
    user_token: str,
    cookies: dict[str, str] | None = None,
    ttl_seconds: int = RUN_BINDING_MAX_TTL_SECONDS,
    instance_id: str | None = None,
    generation: int | None = None,
) -> None:
    """写运行键（跨进程），存本次运行 userToken 原文 + 同域直传 Cookie。

    读取侧的归属比对不信任回调 body 的 tenant/session，见契约 §4.2；此处只负责
    写入。TTL 取传入值与绝对上限的较小者。 ``instance_id``/``generation`` 为 B2
    run 归属绑定的可选字段（TRD §3.3）。
    """
    ttl = min(ttl_seconds, RUN_BINDING_MAX_TTL_SECONDS) if ttl_seconds > 0 else RUN_BINDING_MAX_TTL_SECONDS
    value: dict[str, Any] = {"user_token": user_token, "cookies": cookies or {}}
    if instance_id is not None:
        value["instance_id"] = instance_id
    if generation is not None:
        value["generation"] = generation
    redis_client.set(_run_binding_key(tenant_id, session_id), json.dumps(value), ex=ttl)


def read_run_binding(tenant_id: str, session_id: str) -> dict[str, Any] | None:
    """读运行键；无占位（未写）返回 None。返回 dict 含 ``user_token`` 与 ``cookies``，
    可选 ``instance_id`` / ``generation``（B2 归属比对用）。"""
    raw = redis_client.get(_run_binding_key(tenant_id, session_id))
    if raw is None:
        return None
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None
    return None


def delete_run_binding(tenant_id: str, session_id: str) -> None:
    """主动删除运行键（session 终止等显式收口）。"""
    redis_client.delete(_run_binding_key(tenant_id, session_id))


def refresh_run_binding(tenant_id: str, session_id: str) -> None:
    """续期运行键 TTL（agent 有活动即续期）。

    只刷新过期时间、不碰值，幂等：键若已不存在则 EXPIRE 静默返回 0，不影响。
    配合「每次工具回调读键成功即续期」，长任务跨多回合也不被 15 分钟 TTL 提前淘汰。
    """
    redis_client.expire(_run_binding_key(tenant_id, session_id), RUN_BINDING_MAX_TTL_SECONDS)


def refresh_login_states(tenant_id: str, user_id: str) -> list[str]:
    """续期某 user 命名空间下全部 ``login_state`` 键（含索引键），返回续期到的 domain 列表。

    与 ``refresh_run_binding`` 同语义：只 EXPIRE、不碰值，键不存在静默跳过。调用点是
    http_surface 工具回调层 —— 每次 attach 上下文成功续 run_binding 的同时，把脱机命名
    空间（``trigger:{id}`` / ``service_api:{app}:{session}``）内的登录态一并续到同档 TTL
    （TRD service-api §7：trigger 态同步受益）；web 用户路径不调用本函数。

    TTL 取 run_binding 同档（15min）：键 TTL 只是「最近活跃窗口」的宿主，键内每项
    expires_at 由使用侧（lifecycle）逐项判断，续期不构成更长授权。
    """
    domains = read_login_state_domains(tenant_id, user_id)
    if not domains:
        return []
    for domain in domains:
        redis_client.expire(_login_state_key(tenant_id, user_id, domain), RUN_BINDING_MAX_TTL_SECONDS)
    redis_client.expire(_login_state_idx_key(tenant_id, user_id), RUN_BINDING_MAX_TTL_SECONDS)
    return domains


# ─────── TTL 工具 ───────


def compute_login_state_ttl_seconds(items: list[dict[str, Any]], now: int | None = None) -> int:
    """按 TRD §5 计算键 TTL：取所有项 expires_at 最早值与当前时刻之差。

    ``items`` 中的元素必须有 ``expires_at`` 字段（int 秒，epoch）。
    空列表或所有项已过期 → 0（应不写入，由调用方处理）。
    """
    if not items:
        return 0
    now = now if now is not None else int(time.time())
    earliest = min(int(c.get("expires_at") or 0) for c in items)
    if earliest <= 0:
        return 0  # 项本身无 expires_at 时由调用方决定；返回 0 表示不应写入
    return max(0, earliest - now)


__all__ = [
    "LOGIN_STATE_IDX_KEY",
    "LOGIN_STATE_KEY",
    "LOGIN_STATE_MAX_TTL_SECONDS",
    "RUN_BINDING_KEY",
    "RUN_BINDING_MAX_TTL_SECONDS",
    "compute_login_state_ttl_seconds",
    "delete_login_state",
    "delete_run_binding",
    "read_login_state",
    "read_login_state_domains",
    "read_run_binding",
    "refresh_login_states",
    "refresh_run_binding",
    "write_login_state",
    "write_run_binding",
]
