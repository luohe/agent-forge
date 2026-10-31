"""触发器登录态捕获 preview 暂存 (决策 8: 敏感 capture 离进程则不能明文长寿)。

设计目标:
- Redis 短 TTL 暂存 (5 分钟), confirm 一次性消费;
- value 是 JSON 明文 (短 TTL + 一次性 32 字节随机 preview_token 作为 key 一部分,
  无 user 关联 — 等同于 perform_login_exchange 的 run_binding 暴露面; 若需更强
  可后续接 KEK 加密, 但 preview 当前语义就是短寿命的 captured items, 与 run_binding
  在敏感度上同级);
- 跨 tenant 防线: 读取时校验 ``tenant_id`` 一致, 不一致返回 ``None`` (资源隐藏);
- key 内置 ``tenant_id`` 段, 即使 token 泄漏也无法跨 tenant 拿出明文.

key 形态:
    ``trigger_login_capture_preview:{tenant_id}:{preview_token}``

与既有 ``login_forward_store`` 一样走 ``serialize_redis_name_arg`` 加 Redis 前缀,
保持 monorepo 内 REDIS_KEY_PREFIX 环境隔离生效。
"""

from __future__ import annotations

import json
import secrets
import time
from typing import Any

from extensions.ext_redis import redis_client
from extensions.redis_names import serialize_redis_name_arg

# 短 TTL 5 分钟: 足够 dialog 打开 + 用户阅读 + 确认; 过期后 confirm 返回 400
PREVIEW_TTL_SECONDS = 5 * 60

_KEY_PREFIX = "trigger_login_capture_preview"

# preview_token 字节数 → urlsafe string 长度 ≈ ceil(4/3 * n) = 43 chars (32 bytes)
_TOKEN_BYTES = 32


def _preview_key(tenant_id: str, preview_token: str) -> str:
    return str(serialize_redis_name_arg(f"{_KEY_PREFIX}:{tenant_id}:{preview_token}"))


def write_capture_preview(
    *,
    tenant_id: str,
    registered_domain: str,
    declaration: dict[str, Any],
    items: list[dict[str, Any]],
    item_expires_at: int,
    capture_source: str,
    trigger_id: str | None = None,
    scope_type: str | None = None,
    scope_id: str | None = None,
    binding_id: str | None = None,
) -> str:
    """生成一次性 ``preview_token``, 把 capture 暂存进 Redis 短 TTL, 返回 token。

    ``declaration`` 是受信任的 ``LoginForwardDeclaration`` 服务端 dump 形态。
    Confirm 阶段要据此重建 declaration dataclass, 不进 Redis 明文也行 — 当前
    最小实现先把 declaration 整体以 JSON 塞进 value。

    Scope 二选一(决策 1 统一表):
    - ``trigger_id`` — trigger 面板路径; payload 形态与泛化前逐字节一致。
    - ``scope_type`` + ``scope_id`` — M2 起的显式 scope 路径 (如 ``service_api``)。

    ``binding_id`` 仅 recapture 路径需要 — 让 confirm 校验 preview_token 与目标
    binding 匹配, 防止跨 binding 顶替。
    """
    preview_token = secrets.token_urlsafe(_TOKEN_BYTES)
    issued_at = int(time.time())
    payload: dict[str, Any] = {
        "registered_domain": registered_domain,
        "declaration": declaration,
        "items": items,
        "item_expires_at": int(item_expires_at),
        "capture_source": capture_source,
        "issued_at": issued_at,
    }
    if scope_type:
        # 显式 scope 路径 (M2): scope_type/scope_id 承载归属, 不复用 trigger_id 键位。
        payload["scope_type"] = scope_type
        payload["scope_id"] = scope_id
    else:
        # trigger 面板路径: 保持泛化前 payload 形态 (trigger_id 位于首键不可依赖,
        # 但键集合与取值类型逐字节一致)。
        payload["trigger_id"] = trigger_id
    if binding_id:
        payload["binding_id"] = binding_id
    key = _preview_key(tenant_id, preview_token)
    redis_client.set(key, json.dumps(payload), ex=PREVIEW_TTL_SECONDS)
    return preview_token


def read_capture_preview(*, tenant_id: str, preview_token: str) -> dict[str, Any] | None:
    """按 (tenant_id, preview_token) 读回 preview dict。

    校验 :data:`tenant_id` 一致 — key 本身就含 tenant_id, 重复校验触发器场景下的
    程序化不一致 (例如有人绕过路由)。任何一步失败 (key 不存在 / JSON decode 失败 /
    形态非法) 都返回 ``None``, 让 controller 翻译为 400 资源隐藏。
    """
    raw = redis_client.get(_preview_key(tenant_id, preview_token))
    if raw is None:
        return None
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def delete_capture_preview(*, tenant_id: str, preview_token: str) -> None:
    """confirm 成功后立即删, 一次性消费。"""
    redis_client.delete(_preview_key(tenant_id, preview_token))


__all__ = [
    "PREVIEW_TTL_SECONDS",
    "delete_capture_preview",
    "read_capture_preview",
    "write_capture_preview",
]
