from core.plugin.runtime_reconcile.reconcile import DaemonUnreachableError, InstalledPlugin, reconcile
from core.plugin.runtime_reconcile.runner import execute


def _plugin(
    source: str = "package",
    name: str = "jdme-tools",
    version: str = "0.0.2",
    installation_id: str = "install-1",
) -> InstalledPlugin:
    return InstalledPlugin(
        tenant_id="tenant-1",
        installation_id=installation_id,
        org="xiazhiqiang14",
        name=name,
        version=version,
        plugin_unique_identifier=f"xiazhiqiang14/{name}:{version}@abc",
        source=source,
    )


class _Daemon:
    def __init__(self, plugins, states, relaunch_error=None):
        self._plugins = plugins
        self._states = states
        self._relaunch_error = relaunch_error
        self.relaunch_calls: list[tuple[str, bytes]] = []

    def list_installed(self):
        return list(self._plugins)

    def runtime_state(self, plugin):
        return self._states[plugin.identity]

    def relaunch(self, plugin, package):
        if self._relaunch_error and plugin.name == "broken":
            raise self._relaunch_error
        self.relaunch_calls.append((plugin.identity, package))
        return "restarted"


def _zip(body: bytes = b"pkg") -> bytes:
    return b"PK\x03\x04" + body


class _Packages:
    def __init__(self, catalog=None, marketplace=None, marketplace_error=None, catalog_error=None):
        self._catalog = catalog or {}
        self._marketplace = marketplace or {}
        self._marketplace_error = marketplace_error
        self._catalog_error = catalog_error

    def from_catalog(self, plugin):
        if self._catalog_error is not None:
            raise self._catalog_error
        return self._catalog.get(plugin.identity)

    def from_marketplace(self, plugin):
        if self._marketplace_error:
            raise self._marketplace_error
        return self._marketplace[plugin.identity]


def test_reconcile_logs_progress_and_restarts_only_down_runtimes():
    running = _plugin(name="running")
    catalogued = _plugin(name="catalogued")
    missing = _plugin(name="local-only")
    market = _plugin(source="marketplace", name="market")
    remote = _plugin(source="remote", name="remote")
    broken = _plugin(name="broken")
    packages = _Packages(
        catalog={
            catalogued.identity: _zip(b"catalog-bytes"),
            broken.identity: _zip(b"broken-bytes"),
        },
        marketplace={market.identity: _zip(b"market-bytes")},
    )
    lines: list[str] = []
    daemon = _Daemon(
        [broken, remote, market, missing, catalogued, running],
        {
            running.identity: "up",
            catalogued.identity: "down",
            missing.identity: "down",
            market.identity: "down",
            broken.identity: "down",
        },
        relaunch_error=RuntimeError("build failed"),
    )
    report = reconcile(daemon, packages, lines.append)

    assert report.total == 6
    assert report.up == 1
    assert report.restarted == 2
    assert report.skipped == 2
    assert report.failed == 1
    assert lines == [
        "plugin-runtime-reconcile plan total=6",
        "plugin-runtime-reconcile 1/6 fail xiazhiqiang14/broken@0.0.2 reason=build failed",
        "plugin-runtime-reconcile 2/6 restart xiazhiqiang14/catalogued@0.0.2 source=catalog",
        "plugin-runtime-reconcile 3/6 skip xiazhiqiang14/local-only@0.0.2 reason=no-package",
        "plugin-runtime-reconcile 4/6 restart xiazhiqiang14/market@0.0.2 source=marketplace",
        "plugin-runtime-reconcile 5/6 skip xiazhiqiang14/remote@0.0.2 reason=remote",
        "plugin-runtime-reconcile 6/6 skip xiazhiqiang14/running@0.0.2 runtime=up",
        "plugin-runtime-reconcile done total=6 up=1 restarted=2 skipped=2 failed=1",
    ]
    assert daemon.relaunch_calls == [
        (catalogued.identity, _zip(b"catalog-bytes")),
        (market.identity, _zip(b"market-bytes")),
    ]


def test_catalog_package_wins_over_marketplace():
    plugin = _plugin(source="marketplace", name="both")
    daemon = _Daemon([plugin], {plugin.identity: "down"})
    packages = _Packages(
        catalog={plugin.identity: _zip(b"from-catalog")},
        marketplace={plugin.identity: _zip(b"from-market")},
    )
    lines: list[str] = []

    reconcile(daemon, packages, lines.append)

    assert daemon.relaunch_calls == [(plugin.identity, _zip(b"from-catalog"))]
    assert any("source=catalog" in line for line in lines)


def test_running_runtime_is_not_reinstalled():
    plugin = _plugin()
    daemon = _Daemon([plugin], {plugin.identity: "up"})
    packages = _Packages(catalog={plugin.identity: _zip()})
    lines: list[str] = []

    report = reconcile(daemon, packages, lines.append)

    assert report.up == 1
    assert report.restarted == 0
    assert daemon.relaunch_calls == []
    assert any("runtime=up" in line for line in lines)


def test_missing_installation_id_fails_before_relaunch():
    plugin = _plugin(installation_id="")
    daemon = _Daemon([plugin], {plugin.identity: "down"})
    packages = _Packages(catalog={plugin.identity: _zip()})
    lines: list[str] = []

    report = reconcile(daemon, packages, lines.append)

    assert report.failed == 1
    assert daemon.relaunch_calls == []
    assert any("reason=missing-installation-id" in line for line in lines)


def test_catalog_read_error_fails_without_writing_a_package():
    plugin = _plugin()
    daemon = _Daemon([plugin], {plugin.identity: "down"})
    packages = _Packages(catalog_error=TimeoutError("oss timeout"))
    lines: list[str] = []

    report = reconcile(daemon, packages, lines.append)

    assert report.failed == 1
    assert report.skipped == 0
    assert daemon.relaunch_calls == []
    assert any("reason=oss timeout" in line for line in lines)


def test_marketplace_error_body_is_not_written():
    plugin = _plugin(source="marketplace", name="market")
    daemon = _Daemon([plugin], {plugin.identity: "down"})
    packages = _Packages(marketplace={plugin.identity: b'{"code":400}'})
    lines: list[str] = []

    report = reconcile(daemon, packages, lines.append)

    assert report.failed == 1
    assert daemon.relaunch_calls == []
    assert any("reason=package-not-zip" in line for line in lines)


def test_running_plugin_gets_icons_only_when_the_asset_directory_is_missing():
    plugin = _plugin()
    package = _zip(b"icon-bytes")
    lines: list[str] = []

    class _UpDaemon(_Daemon):
        def __init__(self, missing: bool):
            super().__init__([plugin], {plugin.identity: "up"})
            self._missing = missing
            self.restored: list[bytes] = []

        def assets_missing(self) -> bool:
            return self._missing

        def restore_assets(self, body: bytes) -> None:
            self.restored.append(body)

    missing = _UpDaemon(True)
    report = reconcile(missing, _Packages(catalog={plugin.identity: package}), lines.append)
    assert report.up == 1
    assert missing.restored == [package]
    assert missing.relaunch_calls == []
    assert any("skip" in line and "runtime=up" in line for line in lines)

    present = _UpDaemon(False)
    reconcile(present, _Packages(catalog={plugin.identity: package}), lines.append)
    assert present.restored == []


def test_execute_logs_start_wait_and_aborts_when_daemon_stays_down():
    lines: list[str] = []

    code = execute(
        probe=lambda: False,
        sleep=lambda: None,
        max_attempts=2,
        reconcile=lambda: None,
        log=lines.append,
    )

    assert code == 1
    assert lines == [
        "plugin-runtime-reconcile start",
        "plugin-runtime-reconcile waiting daemon attempt=1",
        "plugin-runtime-reconcile waiting daemon attempt=2",
        "plugin-runtime-reconcile abort reason=daemon-unreachable",
    ]


def test_execute_aborts_when_listing_loses_the_daemon():
    lines: list[str] = []

    def reconcile_call():
        raise DaemonUnreachableError("reset")

    code = execute(
        probe=lambda: True,
        sleep=lambda: None,
        max_attempts=3,
        reconcile=reconcile_call,
        log=lines.append,
    )

    assert code == 1
    assert lines[-1] == "plugin-runtime-reconcile abort reason=daemon-unreachable"
    assert lines[0] == "plugin-runtime-reconcile start"


def test_execute_returns_zero_after_a_plugin_failure_is_logged_inside_reconcile():
    lines: list[str] = []

    code = execute(
        probe=lambda: True,
        sleep=lambda: None,
        max_attempts=3,
        reconcile=lambda: lines.append("plugin-runtime-reconcile done total=1 up=0 restarted=0 skipped=0 failed=1"),
        log=lines.append,
    )

    assert code == 0
    assert lines[1] == "plugin-runtime-reconcile waiting daemon attempt=1"
