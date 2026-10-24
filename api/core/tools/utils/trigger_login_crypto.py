"""触发器登录态绑定 — KEK 派生与封套(后端 TRD §2 / 决策 1 / 决策 8)。

不复用 ``login_forward_crypto._PLATFORM_SALT_INFO``:
- ``login_forward_crypto`` 的 IKM 是 userToken(身份绑定),用户在场才能解;
- 触发器登录态必须在用户不在位时也能解,IKM 只能是 ``SECRET_KEY`` 派生(决策 1)。

KEK 派生:
- ``HKDF(ikm=SECRET_KEY, salt=(tenant, trigger, domain), info="trigger-login-kek-v{version}")``
- ``version`` 默认 1,密钥轮换时 +1(PG ``tenant_capture_version`` 跟随)。

AES-256-GCM,AAD = ``tenant\\0trigger:{trigger_id}\\0{domain}\\0v{version}``(决策 7)。

风险:``SECRET_KEY`` 泄漏则全量 binding 可解(决策 1 已列);后续
``agent-secret-store`` 落地后改为 key reference。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from configs import dify_config

# ─────── 常量 ───────

#: KEK 派生 info 前缀;与 ``login-state-salt-v0`` 字面量严格不同(决策 1)。
#: 可由环境变量 ``TRIGGER_LOGIN_KEK_INFO_PREFIX`` 覆盖(供平台期密钥轮换联动)。
_KEK_INFO_PREFIX: bytes = os.environ.get("TRIGGER_LOGIN_KEK_INFO_PREFIX", "trigger-login-kek-v").encode()

_AAD_SEPARATOR: bytes = b"\x00"
_NONCE_BYTES: int = 12
_KEK_LENGTH: int = 32

__all__ = [
    "build_aad",
    "derive_kek",
    "open_capture",
    "seal_capture",
]


# ─────── HKDF-SHA256(RFC 5869,与 login_forward_crypto 同套)───────


def _hkdf_sha256(*, ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out = b""
    block = b""
    counter = 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


# ─────── KEK 派生(决策 1)───────


def _kek_info(version: int) -> bytes:
    return _KEK_INFO_PREFIX + str(int(version)).encode()


def derive_kek(tenant_id: str, trigger_id: str, domain: str, version: int = 1) -> bytes:
    """派生触发器登录态 KEK。

    不变量(单测锁定):
    - 相同 (tenant, trigger, domain, version) → 相同 KEK(确定性派生,无随机)。
    - 任一维度不同 → KEK 完全不同(HKDF 雪崩)。
    """
    secret_key = dify_config.SECRET_KEY or ""
    if not secret_key:
        raise RuntimeError("SECRET_KEY 未配置,无法派生 trigger_login 绑定 KEK")
    salt = _AAD_SEPARATOR.join(
        [tenant_id.encode("utf-8"), trigger_id.encode("utf-8"), domain.encode("utf-8")]
    )
    return _hkdf_sha256(
        ikm=secret_key.encode(),
        salt=salt,
        info=_kek_info(version),
        length=_KEK_LENGTH,
    )


# ─────── AAD(决策 7)───────


def build_aad(tenant_id: str, trigger_id: str, domain: str, version: int) -> bytes:
    """构造 AES-GCM AAD,字面量 ``tenant\\0trigger_id\\0domain\\0v{version}``。

    与 ``login_forward_crypto._aad(tenant, user_id, domain_key)`` 不同:
    本 AAD 把 ``trigger_id`` 直接绑进密文,即使 KEK 碰撞也无法跨 trigger 解出明文。
    """
    return _AAD_SEPARATOR.join(
        [
            tenant_id.encode("utf-8"),
            trigger_id.encode("utf-8"),
            domain.encode("utf-8"),
            f"v{int(version)}".encode(),
        ]
    )


# ─────── 封套(seal/open)───────


def seal_capture(kek: bytes, items: list[dict[str, Any]], *, aad: bytes) -> str:
    """AES-256-GCM 加密 items,输出 ``base64.urlsafe(nonce + ct + tag)``。

    - ``nonce`` 每次随机 12 字节,同 items 多次 seal 密文必然不同。
    - ``aad`` 任一字段变动,open 时抛 ``InvalidTag``。
    """
    if len(kek) != _KEK_LENGTH:
        raise ValueError(f"KEK 长度非法: {len(kek)} (期望 {_KEK_LENGTH})")
    nonce = secrets.token_bytes(_NONCE_BYTES)
    plaintext = json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(kek).encrypt(nonce, plaintext, aad)
    return base64.urlsafe_b64encode(nonce + ct).decode("ascii")


def open_capture(kek: bytes, wrapped: str, *, aad: bytes) -> list[dict[str, Any]]:
    """解封 ``seal_capture`` 输出;KEK 错、AAD 错、密文篡改任一发生抛 ``InvalidTag``。"""
    if len(kek) != _KEK_LENGTH:
        raise ValueError(f"KEK 长度非法: {len(kek)} (期望 {_KEK_LENGTH})")
    raw = base64.urlsafe_b64decode(wrapped.encode("ascii"))
    nonce, ct = raw[:_NONCE_BYTES], raw[_NONCE_BYTES:]
    plaintext = AESGCM(kek).decrypt(nonce, ct, aad)
    items = json.loads(plaintext.decode("utf-8"))
    if not isinstance(items, list):
        raise ValueError("wrapped_capture 解封后必须是 list[dict]")
    return items
