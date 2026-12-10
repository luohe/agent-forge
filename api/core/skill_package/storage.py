"""Skill 包字节存取 — DB 只存 key，字节走 extensions/storage。"""

from extensions.ext_storage import storage

STORAGE_PREFIX = "skill-packages"


def package_key(tenant_id: str, package_id: str) -> str:
    return f"{STORAGE_PREFIX}/{tenant_id}/{package_id}.zip"


def save_package(tenant_id: str, package_id: str, data: bytes) -> str:
    key = package_key(tenant_id, package_id)
    storage.save(key, data)
    return key


def load_package(key: str) -> bytes:
    return storage.load_once(key)


def delete_package(key: str | None) -> None:
    if key:
        storage.delete(key)
