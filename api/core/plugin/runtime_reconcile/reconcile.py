"""控制面重新部署后，把已经安装、但进程不在的插件沙箱重新拉起。

只读目录里的包字节。沙箱不在时，把包写回 daemon 的 plugin_packages 和 plugin 目录，
并把包内图标按 daemon 的哈希写到 assets，由它自己的看门狗启动进程。不卸载、不重装，因此不改安装记录和凭据。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

LOG_PREFIX = "plugin-runtime-reconcile"
Log = Callable[[str], None]


class DaemonUnreachableError(Exception):
    """daemon 在列出安装记录时不可用。"""


@dataclass(frozen=True)
class InstalledPlugin:
    tenant_id: str
    installation_id: str
    org: str
    name: str
    version: str
    plugin_unique_identifier: str
    source: str

    @property
    def identity(self) -> str:
        return f"{self.org}/{self.name}@{self.version}"


class Daemon:
    def list_installed(self) -> list[InstalledPlugin]:
        raise NotImplementedError

    def runtime_state(self, plugin: InstalledPlugin) -> str:
        """返回 up 或 down。down 表示这个容器里没有该沙箱的工作目录。"""
        raise NotImplementedError

    def relaunch(self, plugin: InstalledPlugin, package: bytes) -> str:
        """把包放回 daemon 已安装目录，并等到沙箱起来。成功返回 restarted。"""
        raise NotImplementedError


class Packages:
    def from_catalog(self, plugin: InstalledPlugin) -> bytes | None:
        raise NotImplementedError

    def from_marketplace(self, plugin: InstalledPlugin) -> bytes:
        raise NotImplementedError


@dataclass(frozen=True)
class ReconcileReport:
    total: int
    up: int
    restarted: int
    skipped: int
    failed: int


def reconcile(daemon: Daemon, packages: Packages, log: Log) -> ReconcileReport:
    plugins = sorted(daemon.list_installed(), key=lambda plugin: (plugin.tenant_id, plugin.identity))
    total = len(plugins)
    log(f"{LOG_PREFIX} plan total={total}")
    # 沙箱已经起来时不会重写包。assets 整目录还没有时，用同一份包把图标补上。
    backfill_assets = bool(getattr(daemon, "assets_missing", lambda: False)())
    up = restarted = skipped = failed = 0
    for index, plugin in enumerate(plugins, start=1):
        outcome = _one(daemon, packages, plugin, backfill_assets)
        line = f"{LOG_PREFIX} {index}/{total} {outcome.action} {plugin.identity}"
        if outcome.detail:
            line = f"{line} {outcome.detail}"
        log(line)
        if outcome.bucket == "up":
            up += 1
        elif outcome.bucket == "restarted":
            restarted += 1
        elif outcome.bucket == "skipped":
            skipped += 1
        else:
            failed += 1
    log(f"{LOG_PREFIX} done total={total} up={up} restarted={restarted} skipped={skipped} failed={failed}")
    return ReconcileReport(total=total, up=up, restarted=restarted, skipped=skipped, failed=failed)


@dataclass(frozen=True)
class _Outcome:
    bucket: str
    action: str
    detail: str


def _one(daemon: Daemon, packages: Packages, plugin: InstalledPlugin, backfill_assets: bool) -> _Outcome:
    if plugin.source == "remote":
        return _Outcome("skipped", "skip", "reason=remote")
    if not plugin.installation_id:
        return _Outcome("failed", "fail", "reason=missing-installation-id")
    try:
        state = daemon.runtime_state(plugin)
    except DaemonUnreachableError:
        raise
    except Exception as exc:
        return _Outcome("failed", "fail", f"reason={_short_reason(exc)}")
    if state == "up":
        if backfill_assets:
            _backfill_assets(daemon, packages, plugin)
        return _Outcome("up", "skip", "runtime=up")
    try:
        loaded = _load_package(packages, plugin)
    except DaemonUnreachableError:
        raise
    except Exception as exc:
        return _Outcome("failed", "fail", f"reason={_short_reason(exc)}")
    if loaded is None:
        return _Outcome("skipped", "skip", "reason=no-package")
    source, package = loaded
    if not package.startswith(b"PK"):
        return _Outcome("failed", "fail", "reason=package-not-zip")
    try:
        daemon.relaunch(plugin, package)
    except DaemonUnreachableError:
        raise
    except Exception as exc:
        return _Outcome("failed", "fail", f"reason={_short_reason(exc)}")
    return _Outcome("restarted", "restart", f"source={source}")


def _backfill_assets(daemon: Daemon, packages: Packages, plugin: InstalledPlugin) -> None:
    restore = getattr(daemon, "restore_assets", None)
    if restore is None:
        return
    try:
        loaded = _load_package(packages, plugin)
        if loaded is None:
            return
        _, package = loaded
        if package.startswith(b"PK"):
            restore(package)
    except Exception:
        return


def _load_package(packages: Packages, plugin: InstalledPlugin) -> tuple[str, bytes] | None:
    try:
        catalog_pkg = packages.from_catalog(plugin)
    except FileNotFoundError:
        catalog_pkg = None
    if catalog_pkg:
        return "catalog", catalog_pkg
    if plugin.source != "marketplace":
        return None
    try:
        return "marketplace", packages.from_marketplace(plugin)
    except FileNotFoundError:
        return None


def _short_reason(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    if not text:
        text = type(exc).__name__
    if len(text) > 80:
        return text[:77] + "..."
    return text
