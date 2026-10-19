"""登录态转发出站 — Redis 键模型与读写封装。

本模块是 PRD §7 / TRD §2 / 契约 §4 键模型的 Source of Truth：

- 登录态密文键 ``login_state:{tenant}:{user}:{tool}``：值只存 ``user_token_digest``
  （非原文，见 :mod:`core.tools.utils.login_forward_crypto`），TTL 取各项最早且受
  工具配置上限约束。
- 运行绑定键 ``run_binding:{tenant}:{session}``：跨进程短命键，值存本次运行
  userToken 原文（及同域直传 Cookie），上限 TTL ≤ 15 分钟，运行结束主动 DEL +
  绝对 TTL 兜底。

两把钥匙都必须是 Redis 跨进程键（发消息入口是 Flask 请求，工具回调是 aiohttp
Node 进程），复用 ``extensions.ext_redis.redis_client`` 与 ``serialize_redis_name_arg``
前缀，绝不落进程内 dict。
"""

import json
from typing import Any

from extensions.ext_redis import redis_client
from extensions.redis_names import serialize_redis_name_arg

# 键名常量（逻辑名，落库时经 serialize_redis_name_arg 加 REDIS_KEY_PREFIX）
LOGIN_STATE_KEY = "login_state"
RUN_BINDING_KEY = "run_binding"

# 运行键上限 TTL（秒），契约 §4.2 明确 ≤ 15 分钟兜底。
RUN_BINDING_MAX_TTL_SECONDS = 15 * 60


def _login_state_key(tenant_id: str, user_id: str, tool_key: str) -> str:
    return str(serialize_redis_name_arg(f"{LOGIN_STATE_KEY}:{tenant_id}:{user_id}:{tool_key}"))


def _run_binding_key(tenant_id: str, session_id: str) -> str:
    return str(serialize_redis_name_arg(f"{RUN_BINDING_KEY}:{tenant_id}:{session_id}"))


def write_login_state(
    tenant_id: str,
    user_id: str,
    tool_key: str,
    user_token_digest: bytes,
    ttl_seconds: int,
) -> None:
    """写入登录态密文键。

    ``user_token_digest`` 是 :func:`LoginForwardCrypto.user_token_digest` 的产物
    （二进制），持久化前编码为 latin-1 字符串——密文密钥材料不落日志即由此进入。
    ``value`` 字段仅承载 digest，绝不承载 userToken 原文。
    """
    digest = user_token_digest if isinstance(user_token_digest, bytes) else user_token_digest.encode("utf-8")
    redis_client.set(
        _login_state_key(tenant_id, user_id, tool_key),
        digest.decode("latin-1"),
        ex=min(ttl_seconds, RUN_BINDING_MAX_TTL_SECONDS) if ttl_seconds > 0 else RUN_BINDING_MAX_TTL_SECONDS,
    )


def read_login_state_digest(tenant_id: str, user_id: str, tool_key: str) -> str | None:
    """读取登录态键内的 user_token_digest（latin-1 字符串，非原文）。"""
    raw = redis_client.get(_login_state_key(tenant_id, user_id, tool_key))
    return raw if isinstance(raw, str) else None


def write_run_binding(
    tenant_id: str,
    session_id: str,
    user_token: str,
    cookies: dict[str, str] | None = None,
    ttl_seconds: int = RUN_BINDING_MAX_TTL_SECONDS,
) -> None:
    """写运行键（跨进程），存本次运行 userToken 原文 + 同域直传 Cookie。

    读取侧的归属比对不信任回调 body 的 tenant/session，见契约 §4.2；此处只负责
    写入。TTL 取传入值与绝对上限的较小者。
    """
    ttl = min(ttl_seconds, RUN_BINDING_MAX_TTL_SECONDS) if ttl_seconds > 0 else RUN_BINDING_MAX_TTL_SECONDS
    value: dict[str, Any] = {"user_token": user_token, "cookies": cookies or {}}
    redis_client.set(_run_binding_key(tenant_id, session_id), json.dumps(value), ex=ttl)


def read_run_binding(tenant_id: str, session_id: str) -> dict[str, Any] | None:
    """读运行键；无占位（未写）返回 None。返回 dict 含 ``user_token`` 与 ``cookies``。"""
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
    """主动删除运行键（每次 tool-call 结束 / 运行终态收口）。"""
    redis_client.delete(_run_binding_key(tenant_id, session_id))


def delete_login_state(tenant_id: str, user_id: str, tool_key: str) -> None:
    """删除登录态密文键（userToken 变化时旧键作废）。"""
    redis_client.delete(_login_state_key(tenant_id, user_id, tool_key))