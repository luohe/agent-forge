"""触发器登录态绑定 — KEK 派生与封套单测(决策 1 / 决策 8 风险与缓解 §验证方式 1)。

锁定不变量:
1. 相同 (tenant, trigger, domain, version) → 相同 KEK(确定性派生)。
2. 任一维度(tenant / trigger / domain / version)被改 → KEK 完全不同。
3. 相同 items 多次 ``seal_capture`` 密文必然不同(随机 nonce)。
4. AAD 任一字段( tenant / trigger / domain / version)被改 → ``InvalidTag``。
5. Round-trip: ``open(kek, seal(kek, items, aad=aad), aad=aad) == items``。
"""

from __future__ import annotations

import base64
from collections.abc import Iterator

import pytest
from cryptography.exceptions import InvalidTag

from configs import dify_config
from core.tools.utils.trigger_login_crypto import (
    build_aad,
    derive_kek,
    open_capture,
    seal_capture,
)

_TEST_SECRET = "trigger-login-binding-unit-test-secret"


@pytest.fixture(autouse=True)
def _provide_secret_key() -> Iterator[None]:
    """``tests/unit_tests/conftest.py`` 默认把 ``dify_config.SECRET_KEY`` 置空,
    本模块所有用例必须见识到一个非空 SECRET_KEY 才能派生 KEK。"""
    original = dify_config.SECRET_KEY
    dify_config.SECRET_KEY = _TEST_SECRET
    try:
        yield
    finally:
        dify_config.SECRET_KEY = original


_TENANT = "t-0001"
_TRIGGER = "tri-0001"
_DOMAIN = "example.com"
_VERSION = 1

_ITEMS = [
    {
        "kind": "cookie",
        "name": "thor",
        "value": "abc.jwt.token",
        "domain": "example.com",
        "path": "/",
        "expires_at": 1_800_000_000,
        "http_only": True,
        "secure": True,
    },
    {
        "kind": "header",
        "name": "Authorization",
        "value": "Bearer xyz",
        "source_host": "portal.example.com",
        "expires_at": 1_800_000_000,
    },
]


class TestDeriveKekDeterminism:
    def test_same_inputs_same_kek(self):
        k1 = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        k2 = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        assert k1 == k2
        assert len(k1) == 32

    def test_default_version_is_one(self):
        assert derive_kek(_TENANT, _TRIGGER, _DOMAIN) == derive_kek(_TENANT, _TRIGGER, _DOMAIN, 1)


class TestDeriveKekUniqueness:
    def test_different_tenant_different_kek(self):
        assert derive_kek(_TENANT, _TRIGGER, _DOMAIN) != derive_kek("other-tenant", _TRIGGER, _DOMAIN)

    def test_different_trigger_different_kek(self):
        assert derive_kek(_TENANT, _TRIGGER, _DOMAIN) != derive_kek(_TENANT, "other-trigger", _DOMAIN)

    def test_different_domain_different_kek(self):
        assert derive_kek(_TENANT, _TRIGGER, _DOMAIN) != derive_kek(_TENANT, _TRIGGER, "other.com")

    def test_different_version_different_kek(self):
        assert derive_kek(_TENANT, _TRIGGER, _DOMAIN, 1) != derive_kek(_TENANT, _TRIGGER, _DOMAIN, 2)


class TestRoundTrip:
    def test_round_trip_basic(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = seal_capture(kek, _ITEMS, aad=aad)
        assert open_capture(kek, wrapped, aad=aad) == _ITEMS

    def test_round_trip_empty_items(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = seal_capture(kek, [], aad=aad)
        assert open_capture(kek, wrapped, aad=aad) == []


class TestNonceFreshness:
    def test_same_items_different_ciphertexts(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        w1 = seal_capture(kek, _ITEMS, aad=aad)
        w2 = seal_capture(kek, _ITEMS, aad=aad)
        assert w1 != w2
        # 两端密文都仍可被正确解出
        assert open_capture(kek, w1, aad=aad) == _ITEMS
        assert open_capture(kek, w2, aad=aad) == _ITEMS

    def test_nonce_length_12_bytes(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = seal_capture(kek, _ITEMS, aad=aad)
        raw = base64.urlsafe_b64decode(wrapped)
        assert len(raw) >= 12 + 16  # nonce 至少 12 字节,加 GCM tag 16


class TestAadBinding:
    """AAD 任一字段变化 → 认证失败,跨 namespace 不能解(决策 8 验证 4)。"""

    def _seal_default(self) -> str:
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        return seal_capture(kek, _ITEMS, aad=aad)

    def test_wrong_tenant_in_aad_fails(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = self._seal_default()
        bad_aad = build_aad("other-tenant", _TRIGGER, _DOMAIN, _VERSION)
        with pytest.raises(InvalidTag):
            open_capture(kek, wrapped, aad=bad_aad)

    def test_wrong_trigger_in_aad_fails(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = self._seal_default()
        bad_aad = build_aad(_TENANT, "other-trigger", _DOMAIN, _VERSION)
        with pytest.raises(InvalidTag):
            open_capture(kek, wrapped, aad=bad_aad)

    def test_wrong_domain_in_aad_fails(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = self._seal_default()
        bad_aad = build_aad(_TENANT, _TRIGGER, "other.com", _VERSION)
        with pytest.raises(InvalidTag):
            open_capture(kek, wrapped, aad=bad_aad)

    def test_wrong_version_in_aad_fails(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = self._seal_default()
        bad_aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION + 1)
        with pytest.raises(InvalidTag):
            open_capture(kek, wrapped, aad=bad_aad)

    def test_aad_flip_one_byte_fails(self):
        """AAD 改一字节 → InvalidTag(TRD §2 不变量)。"""
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = seal_capture(kek, _ITEMS, aad=aad)
        flipped = bytes([aad[0] ^ 0x01]) + aad[1:]
        with pytest.raises(InvalidTag):
            open_capture(kek, wrapped, aad=flipped)


class TestCiphertextTamper:
    def test_ciphertext_flip_fails(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = seal_capture(kek, _ITEMS, aad=aad)
        raw = bytearray(base64.urlsafe_b64decode(wrapped))
        raw[-1] ^= 0xFF
        tampered = base64.urlsafe_b64encode(bytes(raw)).decode()
        with pytest.raises(InvalidTag):
            open_capture(kek, tampered, aad=aad)


class TestKekLengthValidation:
    def test_seal_rejects_short_kek(self):
        aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        with pytest.raises(ValueError, match="KEK 长度非法"):
            seal_capture(b"\x00" * 16, _ITEMS, aad=aad)

    def test_open_rejects_short_kek(self):
        kek = derive_kek(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        aad = build_aad(_TENANT, _TRIGGER, _DOMAIN, _VERSION)
        wrapped = seal_capture(kek, _ITEMS, aad=aad)
        with pytest.raises(ValueError, match="KEK 长度非法"):
            open_capture(b"\x00" * 16, wrapped, aad=aad)
