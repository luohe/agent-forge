import base64
import json
from unittest.mock import patch

from core.model_config import encryption


class TestEncryptModelConfig:
    def test_api_key_and_headers_are_encrypted_per_field(self):
        def fake_encrypt(tenant_id, token):
            return f"enc({tenant_id}:{token})"

        with patch.object(encryption, "encrypt_token", side_effect=fake_encrypt):
            raw = encryption.encrypt_model_config(
                tenant_id="t1", api_key="sk-123", extra_headers={"APP-Code": "Dify2025"}
            )
        payload = json.loads(raw)
        assert payload["api_key"] == "enc(t1:sk-123)"
        assert payload["extra_headers"] == {"APP-Code": "enc(t1:Dify2025)"}

    def test_empty_headers_still_emits_key(self):
        with patch.object(encryption, "encrypt_token", return_value="E"):
            raw = encryption.encrypt_model_config(tenant_id="t1", api_key="k", extra_headers=None)
        payload = json.loads(raw)
        assert payload == {"api_key": "E", "extra_headers": {}}


class TestDecryptModelConfig:
    def test_roundtrip_semantics(self):
        with patch.object(encryption, "decrypt_token", side_effect=lambda tenant_id, token: token.removeprefix("enc:")):
            secrets = encryption.decrypt_model_config(
                tenant_id="t1",
                encrypted_config=json.dumps({"api_key": "enc:sk-abc", "extra_headers": {"APP-Code": "enc:Dify2025"}}),
            )
        assert secrets.api_key == "sk-abc"
        assert secrets.extra_headers == {"APP-Code": "Dify2025"}

    def test_missing_extra_headers_defaults_to_empty(self):
        with patch.object(encryption, "decrypt_token", side_effect=lambda tenant_id, token: f"D:{token}"):
            secrets = encryption.decrypt_model_config(tenant_id="t1", encrypted_config=json.dumps({"api_key": "X"}))
        assert secrets.api_key == "D:X"
        assert secrets.extra_headers == {}

    def test_blank_values_are_skipped(self):
        with patch.object(encryption, "decrypt_token", side_effect=lambda tenant_id, token: f"D:{token}"):
            secrets = encryption.decrypt_model_config(
                tenant_id="t1",
                encrypted_config=json.dumps({"api_key": "enc:k", "extra_headers": {"X-Empty": ""}}),
            )
        assert secrets.extra_headers == {}

    def test_encrypted_blob_never_contains_plaintext_key(self):
        """回归保障：密文 JSON 里不允许出现明文 api_key（调用方必须过 encrypt_model_config）。"""

        with patch.object(
            encryption, "encrypt_token", side_effect=lambda tenant_id, token: base64.b64encode(token.encode()).decode()
        ):
            raw = encryption.encrypt_model_config(tenant_id="t1", api_key="sk-plaintext", extra_headers=None)
        assert "sk-plaintext" not in raw


class TestPeekEncryptedConfig:
    def test_peek_returns_keys_and_key_presence(self):
        raw = json.dumps({"api_key": "enc:k", "extra_headers": {"APP-Code": "enc:v"}})
        assert encryption.peek_encrypted_config(raw) == {"has_api_key": True, "extra_header_keys": ["APP-Code"]}

    def test_peek_handles_malformed_blob_defensively(self):
        assert encryption.peek_encrypted_config("not-json") == {"has_api_key": False, "extra_header_keys": []}
