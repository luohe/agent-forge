"""把丢失的沙箱包写回 daemon 0.6.3 已经在看的目录，让它自己启动。不增加路由，也不卸载。"""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

import httpx

from core.plugin.runtime_reconcile.reconcile import DaemonUnreachableError, InstalledPlugin

_PAGE_SIZE = 100
_READY_PARTS = (".venv", "dify", "plugin.json")
_DEFAULT_INSTALLED_PATH = "plugin"
_DEFAULT_PACKAGE_PATH = "plugin_packages"


class DaemonCallError(Exception):
    pass


def runtime_ready_path(working_path: str, plugin: InstalledPlugin) -> Path:
    """daemon 把沙箱放在 {cwd}/{author}/{name}-{version}@{checksum}。"""
    checksum = plugin.plugin_unique_identifier.rsplit("@", 1)[-1]
    folder = f"{plugin.name}-{plugin.version}@{checksum}"
    return Path(working_path) / plugin.org / folder / Path(*_READY_PARTS)


class HttpDaemon:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        client: httpx.Client | None = None,
        working_path: str = "",
        storage_root: str = "",
        installed_path: str = _DEFAULT_INSTALLED_PATH,
        package_path: str = _DEFAULT_PACKAGE_PATH,
        sleep: Callable[[], None] | None = None,
        clock: Callable[[], float] | None = None,
        install_timeout: float = 900.0,
    ):
        self._base_url = str(base_url).rstrip("/") + "/"
        self._api_key = str(api_key)
        self._client = client or httpx.Client(timeout=httpx.Timeout(30.0), trust_env=False)
        self._tenant_ids: Callable[[], list[str]] = lambda: []
        self._working_path = working_path
        self._storage_root = storage_root
        self._installed_path = installed_path
        self._package_path = package_path
        self._sleep = sleep or (lambda: time.sleep(2))
        self._clock = clock or time.monotonic
        self._install_timeout = install_timeout

    def bind_tenants(self, tenant_ids: Callable[[], list[str]]) -> None:
        self._tenant_ids = tenant_ids

    def healthy(self) -> bool:
        try:
            response = self._client.get(self._url("health/check"), headers=self._headers())
        except httpx.TransportError:
            return False
        return response.status_code == 200

    def list_installed(self) -> list[InstalledPlugin]:
        plugins: list[InstalledPlugin] = []
        for tenant_id in self._tenant_ids():
            plugins.extend(self._list_tenant(tenant_id))
        return plugins

    def runtime_state(self, plugin: InstalledPlugin) -> str:
        marker = runtime_ready_path(self._working_path, plugin)
        if marker.is_file():
            return "up"
        return "down"

    def relaunch(self, plugin: InstalledPlugin, package: bytes) -> str:
        # 看门狗先读 plugin_packages 里的包，再根据 plugin 目录决定要不要启动。
        # 包写完再放已安装标记，避免它读到半截文件。
        self._write_bucket(self._package_path, plugin.plugin_unique_identifier, package)
        self._write_bucket(self._installed_path, plugin.plugin_unique_identifier, package)
        self._wait_until_ready(plugin)
        return "restarted"

    def _write_bucket(self, bucket: str, identifier: str, package: bytes) -> None:
        if not package:
            raise DaemonCallError("empty-package")
        path = self._bucket_file(bucket, identifier)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_bytes(package)
        temporary.replace(path)

    def _bucket_file(self, bucket: str, identifier: str) -> Path:
        if not self._storage_root or not bucket or not _safe_identifier(identifier):
            raise DaemonCallError("invalid-identifier")
        root = (Path(self._storage_root) / bucket).resolve()
        target = (root / identifier).resolve()
        if root not in target.parents:
            raise DaemonCallError("invalid-identifier")
        return target

    def _wait_until_ready(self, plugin: InstalledPlugin) -> None:
        if not self._working_path:
            raise DaemonCallError("missing-working-path")
        deadline = self._clock() + self._install_timeout
        while self.runtime_state(plugin) != "up":
            if self._clock() >= deadline:
                raise DaemonCallError("runtime-not-ready")
            self._sleep()

    def _list_tenant(self, tenant_id: str) -> list[InstalledPlugin]:
        plugins: list[InstalledPlugin] = []
        page = 1
        while True:
            payload = self._call(
                "GET",
                f"plugin/{tenant_id}/management/list",
                params={"page": page, "page_size": _PAGE_SIZE, "response_type": "paged"},
            )
            if not isinstance(payload, dict):
                raise DaemonCallError("unexpected-body")
            rows = payload.get("list") or []
            plugins.extend(_plugin(tenant_id, row) for row in rows)
            total = int(payload.get("total") or 0)
            if page * _PAGE_SIZE >= total or not rows:
                break
            page += 1
        return plugins

    def _call(self, method: str, path: str, server_error: str = "unreachable", **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, self._url(path), headers=self._headers(), **kwargs)
        except httpx.TransportError as exc:
            raise DaemonUnreachableError(str(exc)) from exc
        if response.status_code >= 500 and server_error == "unreachable":
            raise DaemonUnreachableError(f"http-{response.status_code}")
        if response.status_code >= 400:
            raise DaemonCallError(f"http-{response.status_code}")
        body = response.json()
        if not isinstance(body, dict):
            raise DaemonCallError("unexpected-body")
        code = body.get("code", 0)
        if code not in (0, None):
            raise DaemonCallError(str(body.get("message") or f"code-{code}"))
        return body.get("data")

    def _url(self, path: str) -> str:
        return urljoin(self._base_url, path.lstrip("/"))

    def _headers(self) -> dict[str, str]:
        return {"X-Api-Key": self._api_key, "Accept": "application/json"}


def _safe_identifier(identifier: str) -> bool:
    if not identifier or identifier.startswith(("/", "\\")):
        return False
    parts = Path(identifier).parts
    return bool(parts) and ".." not in parts and "@" in identifier


def _plugin(tenant_id: str, raw: dict[str, Any]) -> InstalledPlugin:
    plugin_id = str(raw.get("plugin_id") or "")
    declaration = raw.get("declaration") if isinstance(raw.get("declaration"), dict) else {}
    org = str(declaration.get("author") or "")
    name = str(declaration.get("name") or "")
    if "/" in plugin_id and (not org or not name):
        parsed_org, parsed_name = plugin_id.split("/", 1)
        org = org or parsed_org
        name = name or parsed_name
    org = org or "unknown"
    name = name or plugin_id or "unknown"
    source = str(raw.get("source") or "package").lower()
    installation_id = str(raw.get("installation_id") or raw.get("id") or "")
    return InstalledPlugin(
        tenant_id=tenant_id,
        installation_id=installation_id,
        org=org,
        name=name,
        version=str(raw.get("version") or ""),
        plugin_unique_identifier=str(raw.get("plugin_unique_identifier") or ""),
        source=source,
    )
