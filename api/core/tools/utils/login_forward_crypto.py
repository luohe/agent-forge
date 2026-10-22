"""登录态转发出站 — 加解密与钥匙派生（Source of Truth）。

本模块实现 PRD §7 / TRD §2 的加密契约：

- 平台盐是 ``SECRET_KEY`` 经 HKDF-SHA256 派生的独立、稳定 32 字节盐，
  派生 info 与登录态密钥 info 严格不同字面量；平台盐非 ``SECRET_KEY`` 原值直用。
- 用户 token 不是高熵密钥源：先 ``user_token_digest = HMAC-SHA256(key=userToken,
  msg=(tenant, user, tool))`` 做身份绑定，再将 digest 作为 HKDF 的 ikm 与平台盐一起
  派生登录态密钥。两样同时在场才推得出钥匙，缺一不可。
- AES-256-GCM，每次写入用密码学随机 12 字节 nonce（不从 userToken / 平台盐推导），
  密文 + 认证标签 + nonce + 版本头一起序列化入 Redis 值。
- AAD 绑定 ``tenant + user + registered_domain``，密文不可搬挪到别的租户/用户/域名下。
  本需求键模型为 `(tenant, user, registered_domain)`（共享），加密绑定维度与键维度一致；
  参数命名由 ``tool_key`` 改为 ``domain_key`` 反映实际语义。
"""

import hashlib
import hmac

from Crypto.Cipher import AES
from Crypto.Random import get_random_bytes

from configs import dify_config

# 加密契约常量（恒为固定值，语言体不得出现二选一分支）
_SALT_DERIVE_INFO = b"login-state-salt-derive-v1"
_KEY_INFO = b"login-state-salt-v0"
_NONCE_BYTES = 12
_TAG_BYTES = 16
_VERSION = 0  # 版本头，本期恒 0，为盐轮换预留


class LoginForwardCryptoError(Exception):
    """登录态加解密失败。"""


class LoginForwardCrypto:
    """登录态密文加解密器，封装平台盐派生、钥匙派生与 AES-256-GCM 往返。"""

    def __init__(self, secret_key: str | None = None) -> None:
        secret_key = secret_key or dify_config.SECRET_KEY or ""
        if not secret_key:
            raise LoginForwardCryptoError("SECRET_KEY 未配置，无法派生平台盐")
        self._platform_salt = self._derive_platform_salt(secret_key)

    @staticmethod
    def _derive_platform_salt(secret_key: str) -> bytes:
        """确定性派生平台盐（单一实现）。"""
        return LoginForwardCrypto.hkdf_sha256(
            ikm=secret_key.encode(),
            salt=b"",
            info=_SALT_DERIVE_INFO,
            length=32,
        )

    @staticmethod
    def hkdf_sha256(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
        """RFC 5869 HKDF-SHA256 的 extract + expand，返回指定长度输出。"""
        prk = hmac.new(salt, ikm, hashlib.sha256).digest()
        out = b""
        block = b""
        counter = 1
        while len(out) < length:
            block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
            out += block
            counter += 1
        return out[:length]

    @staticmethod
    def user_token_digest(user_token: str, tenant_id: str, user_id: str, domain_key: str) -> bytes:
        """身份绑定 digest（非高熵源）。``domain_key`` 为注册域（PSL 计算结果）。"""
        msg = f"{tenant_id}\x00{user_id}\x00{domain_key}".encode()
        return hmac.new(user_token.encode("utf-8"), msg, hashlib.sha256).digest()

    def derive_key(self, user_token: str, tenant_id: str, user_id: str, domain_key: str) -> bytes:
        digest = self.user_token_digest(user_token, tenant_id, user_id, domain_key)
        return self.hkdf_sha256(ikm=digest, salt=self._platform_salt, info=_KEY_INFO, length=32)

    def encrypt(
        self, plaintext: bytes, tenant_id: str, user_id: str, domain_key: str, user_token: str
    ) -> bytes:
        """AES-256-GCM 加密，返回 ``版本头 + nonce + 密文 + tag`` 序列化字节。"""
        key = self.derive_key(user_token, tenant_id, user_id, domain_key)
        aad = self._aad(tenant_id, user_id, domain_key)
        nonce = get_random_bytes(_NONCE_BYTES)
        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
        cipher.update(aad)
        ciphertext, tag = cipher.encrypt_and_digest(plaintext)
        return bytes([_VERSION]) + nonce + ciphertext + tag

    def decrypt(
        self,
        payload: bytes,
        tenant_id: str,
        user_id: str,
        domain_key: str,
        user_token: str,
    ) -> bytes:
        """解密 ``encrypt`` 的输出；版本头不匹配、认证失败均抛异常。"""
        if len(payload) < 1 + _NONCE_BYTES + _TAG_BYTES:
            raise LoginForwardCryptoError("密文长度非法")
        version = payload[0]
        if version != _VERSION:
            raise LoginForwardCryptoError(f"不支持的盐版本头: {version}")
        nonce = payload[1 : 1 + _NONCE_BYTES]
        tag = payload[-_TAG_BYTES:]
        ciphertext = payload[1 + _NONCE_BYTES : -_TAG_BYTES]

        key = self.derive_key(user_token, tenant_id, user_id, domain_key)
        aad = self._aad(tenant_id, user_id, domain_key)
        cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
        cipher.update(aad)
        try:
            return cipher.decrypt_and_verify(ciphertext, tag)
        except ValueError as e:
            raise LoginForwardCryptoError("认证失败：AAD 或 nonce 不匹配") from e

    @staticmethod
    def _aad(tenant_id: str, user_id: str, domain_key: str) -> bytes:
        return f"{tenant_id}\x00{user_id}\x00{domain_key}".encode()