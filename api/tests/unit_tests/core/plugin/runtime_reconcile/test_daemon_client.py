import hashlib
import io
import zipfile

import httpx
import pytest

from core.plugin.runtime_reconcile.daemon_client import (
    DaemonCallError,
    HttpDaemon,
    asset_filename,
    runtime_ready_path,
)
from core.plugin.runtime_reconcile.reconcile import DaemonUnreachableError, InstalledPlugin


def _plugin() -> InstalledPlugin:
    return InstalledPlugin(
        tenant_id="tenant-1",
        installation_id="install-1",
        org="langgenius",
        name="openai",
        version="1.0.3",
        plugin_unique_identifier="langgenius/openai:1.0.3@abc",
        source="package",
    )


def _client(handler, working_path: str = "") -> HttpDaemon:
    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    daemon = HttpDaemon(
        "http://plugin-daemon:5002",
        "test-key",
        client=client,
        working_path=working_path,
        sleep=lambda: None,
        clock=lambda: 0,
        install_timeout=10,
    )
    daemon.bind_tenants(lambda: ["tenant-1"])
    return daemon


def _ok(data) -> httpx.Response:
    return httpx.Response(200, json={"code": 0, "message": "ok", "data": data})


def test_lists_plugins_and_treats_a_missing_working_directory_as_down(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-Api-Key"] == "test-key"
        assert request.url.path.endswith("/management/list")
        return _ok(
            {
                "list": [
                    {
                        "id": "row-1",
                        "installation_id": "install-1",
                        "plugin_id": "langgenius/openai",
                        "version": "1.0.3",
                        "plugin_unique_identifier": "langgenius/openai:1.0.3@abc",
                        "source": "package",
                        "declaration": {"author": "langgenius", "name": "openai"},
                    }
                ],
                "total": 1,
            }
        )

    daemon = _client(handler, working_path=str(tmp_path))
    plugins = daemon.list_installed()

    assert plugins == [_plugin()]
    assert daemon.runtime_state(plugins[0]) == "down"


def test_ready_marker_counts_as_up(tmp_path):
    plugin = _plugin()
    runtime_ready_path(str(tmp_path), plugin).parent.mkdir(parents=True)
    runtime_ready_path(str(tmp_path), plugin).write_bytes(b"{}")
    daemon = _client(lambda request: _ok({}), working_path=str(tmp_path))

    assert daemon.runtime_state(plugin) == "up"


def test_relaunch_writes_the_package_before_the_installed_marker(tmp_path):
    plugin = _plugin()
    runtime_ready_path(str(tmp_path / "cwd"), plugin).parent.mkdir(parents=True)
    runtime_ready_path(str(tmp_path / "cwd"), plugin).write_bytes(b"{}")

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(request.url.path)

    daemon = _client(handler, working_path=str(tmp_path / "cwd"))
    daemon._storage_root = str(tmp_path / "storage")

    assert daemon.relaunch(plugin, b"pkg-bytes") == "restarted"
    identifier = plugin.plugin_unique_identifier
    assert (tmp_path / "storage" / "plugin_packages" / identifier).read_bytes() == b"pkg-bytes"
    assert (tmp_path / "storage" / "plugin" / identifier).read_bytes() == b"pkg-bytes"
    assert not list((tmp_path / "storage").rglob("*.tmp"))


def test_relaunch_rejects_an_identifier_that_leaves_the_storage_root(tmp_path):
    plugin = _plugin()
    plugin = InstalledPlugin(
        tenant_id=plugin.tenant_id,
        installation_id=plugin.installation_id,
        org=plugin.org,
        name=plugin.name,
        version=plugin.version,
        plugin_unique_identifier="../outside@abc",
        source=plugin.source,
    )
    daemon = _client(lambda request: _ok({}), working_path=str(tmp_path / "cwd"))
    daemon._storage_root = str(tmp_path / "storage")

    with pytest.raises(DaemonCallError, match="invalid-identifier"):
        daemon.relaunch(plugin, b"pkg-bytes")
    assert not (tmp_path / "outside@abc").exists()
    assert not (tmp_path / "storage").exists()


def test_relaunch_writes_icons_with_the_daemon_asset_hash(tmp_path):
    icon = b"<svg>icon</svg>"
    dark = b"\x89PNG\r\n"
    package = _package({"_assets/icon.svg": icon, "_assets/icons/dark.png": dark, "README.md": b"hi"})
    plugin = _plugin()
    runtime_ready_path(str(tmp_path / "cwd"), plugin).parent.mkdir(parents=True)
    runtime_ready_path(str(tmp_path / "cwd"), plugin).write_bytes(b"{}")
    daemon = _client(lambda request: _ok({}), working_path=str(tmp_path / "cwd"))
    daemon._storage_root = str(tmp_path / "storage")

    assert daemon.relaunch(plugin, package) == "restarted"

    icon_path = tmp_path / "storage" / "assets" / asset_filename("icon.svg", icon)
    dark_path = tmp_path / "storage" / "assets" / asset_filename("icons/dark.png", dark)
    assert icon_path.read_bytes() == icon
    assert dark_path.read_bytes() == dark
    assert asset_filename("icon.svg", icon) == hashlib.sha256(icon + b"icon.svg").hexdigest() + ".svg"
    assert not (tmp_path / "storage" / "assets" / "README.md").exists()
    assert not list((tmp_path / "storage").rglob("*.tmp"))


def test_relaunch_still_starts_when_the_package_has_no_icons(tmp_path):
    plugin = _plugin()
    runtime_ready_path(str(tmp_path / "cwd"), plugin).parent.mkdir(parents=True)
    runtime_ready_path(str(tmp_path / "cwd"), plugin).write_bytes(b"{}")
    daemon = _client(lambda request: _ok({}), working_path=str(tmp_path / "cwd"))
    daemon._storage_root = str(tmp_path / "storage")

    assert daemon.relaunch(plugin, b"not-a-zip") == "restarted"
    assert daemon.relaunch(plugin, _package({"manifest.yaml": b"icon: icon.svg\n"})) == "restarted"
    assert not (tmp_path / "storage" / "assets").exists()


def test_relaunch_ignores_an_asset_path_that_leaves_the_package(tmp_path):
    plugin = _plugin()
    runtime_ready_path(str(tmp_path / "cwd"), plugin).parent.mkdir(parents=True)
    runtime_ready_path(str(tmp_path / "cwd"), plugin).write_bytes(b"{}")
    daemon = _client(lambda request: _ok({}), working_path=str(tmp_path / "cwd"))
    daemon._storage_root = str(tmp_path / "storage")

    daemon.relaunch(plugin, _package({"_assets/../../outside.svg": b"nope", "_assets/icon.svg": b"<svg/>"}))

    assert not (tmp_path / "outside.svg").exists()
    assert (tmp_path / "storage" / "assets" / asset_filename("icon.svg", b"<svg/>")).is_file()


def test_relaunch_fails_when_the_runtime_never_starts(tmp_path):
    ticks = iter([0, 11])

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(request.url.path)

    daemon = HttpDaemon(
        "http://plugin-daemon:5002",
        "test-key",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        working_path=str(tmp_path / "cwd"),
        storage_root=str(tmp_path / "storage"),
        sleep=lambda: None,
        clock=lambda: next(ticks),
        install_timeout=10,
    )
    with pytest.raises(DaemonCallError, match="runtime-not-ready"):
        daemon.relaunch(_plugin(), b"pkg")
    identifier = _plugin().plugin_unique_identifier
    assert (tmp_path / "storage" / "plugin_packages" / identifier).read_bytes() == b"pkg"


def test_transport_error_while_listing_is_daemon_unreachable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    daemon = _client(handler)

    with pytest.raises(DaemonUnreachableError):
        daemon.list_installed()


def test_health_uses_the_existing_daemon_check():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/health/check"
        return httpx.Response(200, json={"platform": "local"})

    assert _client(handler).healthy() is True


def _package(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def test_health_is_false_when_the_daemon_refuses_the_connection():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    assert _client(handler).healthy() is False
