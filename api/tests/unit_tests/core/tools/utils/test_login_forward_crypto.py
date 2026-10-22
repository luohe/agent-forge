"""登录态加解密契约单测。

锁定 PRD §7 / TRD §2 的加密不变量：
- 往返加解密。
- 平台盐是 SECRET_KEY 的派生值，非原值直用；盐派生 info ≠ 密钥 info。
- 平台盐与 userToken 缺一不可解。
- AAD 跨键拘束：改了 tenant/user/tool 任一，认证失败。
- nonce 每次唯一、非空；覆盖重写跨调用 nonce 不重复。
"""

import pytest

from core.tools.utils.login_forward_crypto import LoginForwardCrypto, LoginForwardCryptoError

SECRET = "unit-test-secret-key"
TENANT = "tenant-1"
USER = "user-1"
TOOL = "tool-1"
TOKEN = "user-token-abc"


def _crypto(secret: str = SECRET) -> LoginForwardCrypto:
    return LoginForwardCrypto(secret_key=secret)


class TestRoundTrip:
    def test_round_trip(self):
        c = _crypto()
        plaintext = b'{"token": "x", "expires_in": 3600}'
        payload = c.encrypt(plaintext, TENANT, USER, TOOL, TOKEN)
        assert c.decrypt(payload, TENANT, USER, TOOL, TOKEN) == plaintext

    def test_empty_plaintext(self):
        c = _crypto()
        payload = c.encrypt(b"", TENANT, USER, TOOL, TOKEN)
        assert c.decrypt(payload, TENANT, USER, TOOL, TOKEN) == b""


class TestSaltDerivation:
    def test_salt_is_derived_not_raw_secret(self):
        c = _crypto()
        assert c._platform_salt != SECRET.encode()

    def test_salt_derive_info_differs_from_key_info(self):
        # 派生 info 与密钥 info 字面量严格不同
        from core.tools.utils.login_forward_crypto import _KEY_INFO, _SALT_DERIVE_INFO

        assert _SALT_DERIVE_INFO != _KEY_INFO

    def test_salt_stable_across_instances(self):
        assert _crypto()._platform_salt == _crypto()._platform_salt


class TestKeysRequired:
    def test_wrong_user_token_fails(self):
        c = _crypto()
        payload = c.encrypt(b"data", TENANT, USER, TOOL, TOKEN)
        with pytest.raises(LoginForwardCryptoError):
            c.decrypt(payload, TENANT, USER, TOOL, "different-token")

    def test_wrong_derived_key_fails(self):
        # 不同 secret → 不同平台盐 → 解不开
        c1 = _crypto("secret-a")
        c2 = _crypto("secret-b")
        payload = c1.encrypt(b"data", TENANT, USER, TOOL, TOKEN)
        with pytest.raises(LoginForwardCryptoError):
            c2.decrypt(payload, TENANT, USER, TOOL, TOKEN)

    def test_missing_secret_key_raises(self):
        with pytest.raises(LoginForwardCryptoError):
            LoginForwardCrypto(secret_key="")


class TestAadBinding:
    def _encrypt(self, c):
        return c.encrypt(b"data", TENANT, USER, TOOL, TOKEN)

    def test_wrong_tenant_fails(self):
        c = _crypto()
        payload = self._encrypt(c)
        with pytest.raises(LoginForwardCryptoError):
            c.decrypt(payload, "other-tenant", USER, TOOL, TOKEN)

    def test_wrong_user_fails(self):
        c = _crypto()
        payload = self._encrypt(c)
        with pytest.raises(LoginForwardCryptoError):
            c.decrypt(payload, TENANT, "other-user", TOOL, TOKEN)

    def test_wrong_tool_fails(self):
        c = _crypto()
        payload = self._encrypt(c)
        with pytest.raises(LoginForwardCryptoError):
            c.decrypt(payload, TENANT, USER, "other-tool", TOKEN)


class TestNonce:
    def test_nonce_unique_across_encrypt(self):
        c = _crypto()
        p1 = c.encrypt(b"data", TENANT, USER, TOOL, TOKEN)
        p2 = c.encrypt(b"data", TENANT, USER, TOOL, TOKEN)
        assert p1 != p2  # nonce 随机 → 密文必然不同

    def test_nonce_not_empty(self):
        c = _crypto()
        payload = c.encrypt(b"data", TENANT, USER, TOOL, TOKEN)
        # 版本头 1B + nonce 12B 在前，tag 16B 在后
        nonce = payload[1:13]
        assert len(nonce) == 12


class TestTamperResistance:
    def test_version_header_mismatch(self):
        c = _crypto()
        payload = c.encrypt(b"data", TENANT, USER, TOOL, TOKEN)
        tampered = bytes([99]) + payload[1:]
        with pytest.raises(LoginForwardCryptoError):
            c.decrypt(tampered, TENANT, USER, TOOL, TOKEN)

    def test_ciphertext_tamper_fails(self):
        c = _crypto()
        payload = c.encrypt(b"data", TENANT, USER, TOOL, TOKEN)
        mutated = bytearray(payload)
        mutated[-17] ^= 0xFF
        with pytest.raises(LoginForwardCryptoError):
            c.decrypt(bytes(mutated), TENANT, USER, TOOL, TOKEN)
