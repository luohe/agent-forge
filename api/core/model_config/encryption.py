from __future__ import annotations

import json
from dataclasses import dataclass, field

from core.helper.encrypter import decrypt_token, encrypt_token


@dataclass(frozen=True)
class ModelConfigSecrets:
    """解密后的配置凭据（明文仅存在于 console 进程内，不下发非受信面）。"""

    api_key: str
    extra_headers: dict[str, str] = field(default_factory=dict)


def encrypt_model_config(tenant_id: str, api_key: str, extra_headers: dict[str, str] | None = None) -> str:
    """生成 model_configs.encrypted_config 的 JSON 存储体（secret 字段逐个 tenant RSA 加密）。"""
    payload = {
        "api_key": encrypt_token(tenant_id, api_key),
        "extra_headers": {key: encrypt_token(tenant_id, value) for key, value in (extra_headers or {}).items()},
    }
    return json.dumps(payload, ensure_ascii=False)


def decrypt_model_config(tenant_id: str, encrypted_config: str) -> ModelConfigSecrets:
    raw = json.loads(encrypted_config)
    headers = {key: decrypt_token(tenant_id, value) for key, value in (raw.get("extra_headers") or {}).items() if value}
    return ModelConfigSecrets(api_key=decrypt_token(tenant_id, raw["api_key"]), extra_headers=headers)


def peek_encrypted_config(encrypted_config: str) -> dict:
    """只读密文 JSON 的形态信息用于列表/详情展示，绝不解密、绝不回传 secret 值。"""
    try:
        raw = json.loads(encrypted_config)
    except (TypeError, json.JSONDecodeError):
        return {"has_api_key": False, "extra_header_keys": []}
    if not isinstance(raw, dict):
        return {"has_api_key": False, "extra_header_keys": []}
    return {
        "has_api_key": bool(raw.get("api_key")),
        "extra_header_keys": [key for key, value in (raw.get("extra_headers") or {}).items() if value],
    }
