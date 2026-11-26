"""一次启动对账。supervisord 在 plugin_daemon 之后拉起，跑完即退出。"""

from __future__ import annotations

import os
import sys
import time

from sqlalchemy import create_engine, text

from configs import dify_config
from core.helper.marketplace import download_plugin_pkg
from core.plugin.runtime_reconcile.daemon_client import HttpDaemon
from core.plugin.runtime_reconcile.reconcile import InstalledPlugin, reconcile
from core.plugin.runtime_reconcile.runner import execute
from extensions.ext_storage import Storage

_CATALOG_SQL = text(
    """
    SELECT pkg_key
    FROM plugin_catalog_entries
    WHERE org = :org AND name = :name AND version = :version
    LIMIT 1
    """
)
_TENANT_SQL = text("SELECT id FROM tenants")
_DEFAULT_WORKING_PATH = "/export/plugin_daemon/cwd"
_DEFAULT_STORAGE_ROOT = "/export/plugin_daemon/storage"


class _CatalogMarketplacePackages:
    def __init__(self, engine) -> None:
        self._engine = engine
        self._storage = None

    def from_catalog(self, plugin: InstalledPlugin) -> bytes | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                _CATALOG_SQL,
                {"org": plugin.org, "name": plugin.name, "version": plugin.version},
            ).first()
        if row is None or not row[0]:
            return None
        if self._storage is None:
            self._storage = Storage.get_storage_factory(dify_config.STORAGE_TYPE)()
        return _require_zip(self._storage.load_once(row[0]))

    def from_marketplace(self, plugin: InstalledPlugin) -> bytes:
        try:
            package = download_plugin_pkg(plugin.plugin_unique_identifier)
        except ValueError as exc:
            if str(exc) == "file not found":
                raise FileNotFoundError(str(exc)) from exc
            raise
        return _require_zip(package)


def _require_zip(package: bytes) -> bytes:
    if not package.startswith(b"PK"):
        raise ValueError("package-not-zip")
    return package


def _log(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def main() -> int:
    engine = create_engine(dify_config.SQLALCHEMY_DATABASE_URI)
    daemon = HttpDaemon(
        dify_config.PLUGIN_DAEMON_URL,
        dify_config.PLUGIN_DAEMON_KEY,
        working_path=os.environ.get("PLUGIN_WORKING_PATH", _DEFAULT_WORKING_PATH),
        storage_root=os.environ.get("PLUGIN_STORAGE_LOCAL_ROOT", _DEFAULT_STORAGE_ROOT),
        installed_path=os.environ.get("PLUGIN_INSTALLED_PATH", "plugin"),
        package_path=os.environ.get("PLUGIN_PACKAGE_CACHE_PATH", "plugin_packages"),
        media_path=os.environ.get("PLUGIN_MEDIA_CACHE_PATH", "assets"),
    )
    daemon.bind_tenants(lambda: _tenant_ids(engine))
    packages = _CatalogMarketplacePackages(engine)
    return execute(
        probe=daemon.healthy,
        sleep=lambda: time.sleep(2),
        max_attempts=60,
        reconcile=lambda: reconcile(daemon, packages, _log),
        log=_log,
    )


def _tenant_ids(engine) -> list[str]:
    with engine.connect() as conn:
        return [str(row[0]) for row in conn.execute(_TENANT_SQL)]


if __name__ == "__main__":
    raise SystemExit(main())
