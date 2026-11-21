"""插件目录 storage 存取 — 统一 key 前缀，字节落 extensions/storage，DB 只存 key。

包体 / icon / README 的字节不落 DB（决策 9 / 12），统一走 api/extensions/storage
（多后端，含台内 OSS）。key 格式：``plugin-catalog/{entry_id}{suffix}``。
"""

from extensions.ext_storage import storage

STORAGE_PREFIX = "plugin-catalog"

_PKG_SUFFIX = ".difypkg"
_ICON_SUFFIX = ".icon"
_README_SUFFIX = ".md"


def _key(entry_id: str, suffix: str) -> str:
    return f"{STORAGE_PREFIX}/{entry_id}{suffix}"


def pkg_key(entry_id: str) -> str:
    return _key(entry_id, _PKG_SUFFIX)


def icon_key(entry_id: str) -> str:
    return _key(entry_id, _ICON_SUFFIX)


def readme_key(entry_id: str) -> str:
    return _key(entry_id, _README_SUFFIX)


def save_pkg(entry_id: str, data: bytes) -> str:
    key = pkg_key(entry_id)
    storage.save(key, data)
    return key


def save_icon(entry_id: str, data: bytes | None) -> str | None:
    if not data:
        return None
    key = icon_key(entry_id)
    storage.save(key, data)
    return key


def save_readme(entry_id: str, data: str | None) -> str | None:
    if not data:
        return None
    key = readme_key(entry_id)
    storage.save(key, data.encode("utf-8"))
    return key


def load_pkg(key: str) -> bytes:
    return storage.load_once(key)


def load_icon(key: str) -> bytes:
    return storage.load_once(key)


def load_readme(key: str) -> str:
    return storage.load_once(key).decode("utf-8", errors="replace")


def delete_keys(*keys: str | None) -> None:
    """删除一组 storage key；None / 空串跳过。"""
    for key in keys:
        if key:
            storage.delete(key)
