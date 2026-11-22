import json
import logging
import operator
import typing

import click
from celery import shared_task

from core.plugin.catalog.service import PluginCatalogService
from core.plugin.entities.marketplace import MarketplacePluginSnapshot
from core.plugin.entities.plugin import PluginInstallation, PluginInstallationSource
from core.plugin.impl.plugin import PluginInstaller
from core.plugin.plugin_service import PluginService
from extensions.ext_database import db
from extensions.ext_redis import redis_client
from models.plugin_catalog import PluginCatalogStatus
from packaging.version import InvalidVersion, Version
from models.account import (
    TenantPluginAutoUpgradeCategory,
    TenantPluginAutoUpgradeMode,
    TenantPluginAutoUpgradeStrategySetting,
)

logger = logging.getLogger(__name__)

PluginCategory = TenantPluginAutoUpgradeCategory
RETRY_TIMES_OF_ONE_PLUGIN_IN_ONE_TENANT = 3
CACHE_REDIS_KEY_PREFIX = "plugin_autoupgrade_check_task:cached_plugin_snapshot:"
CACHE_REDIS_TTL = 60 * 60  # 1 hour


def _get_redis_cache_key(plugin_id: str) -> str:
    """Generate Redis cache key for plugin manifest."""
    return f"{CACHE_REDIS_KEY_PREFIX}{plugin_id}"


def _get_cached_manifest(plugin_id: str) -> typing.Union[MarketplacePluginSnapshot, None, bool]:
    """
    Get cached plugin manifest from Redis.
    Returns:
        - MarketplacePluginSnapshot: if found in cache
        - None: if cached as not found (marketplace returned no result)
        - False: if not in cache at all
    """
    try:
        key = _get_redis_cache_key(plugin_id)
        cached_data = redis_client.get(key)
        if cached_data is None:
            return False

        cached_json = json.loads(cached_data)
        if cached_json is None:
            return None

        return MarketplacePluginSnapshot.model_validate(cached_json)
    except Exception:
        logger.exception("Failed to get cached manifest for plugin %s", plugin_id)
        return False


def marketplace_batch_fetch_plugin_manifests(
    plugin_ids_plain_list: list[str],
) -> list[MarketplacePluginSnapshot]:
    """
    Fetch plugin manifests from Redis cache only.
    This function assumes fetch_global_plugin_manifest() has been called
    to pre-populate the cache with all marketplace plugins.
    """
    result: list[MarketplacePluginSnapshot] = []

    # Check Redis cache for each plugin
    for plugin_id in plugin_ids_plain_list:
        cached_result = _get_cached_manifest(plugin_id)
        if not isinstance(cached_result, MarketplacePluginSnapshot):
            # cached_result is False (not in cache) or None (cached as not found)
            logger.warning("plugin %s not found in cache, skipping", plugin_id)
            continue

        result.append(cached_result)

    return result


def _normalize_category(category: PluginCategory | str | None) -> str | None:
    if category is None:
        return None
    if isinstance(category, PluginCategory):
        return category.value
    return str(category)


def _version(value: str) -> Version | None:
    try:
        return Version(value)
    except InvalidVersion:
        return None


def _is_newer_version(candidate: str, current: str) -> bool:
    new = _version(candidate)
    old = _version(current)
    if new is None or old is None:
        return False
    return new > old


def _is_patch_update(candidate: str, current: str) -> bool:
    """同一主版本、次版本下的补丁变化，和官方市场「仅修复」的判断一致。"""
    new = _version(candidate)
    old = _version(current)
    if new is None or old is None or new <= old:
        return False
    return new.major == old.major and new.minor == old.minor and new.micro != old.micro


def _catalog_upgrade_target(versions: list, current_version: str, strategy_setting: TenantPluginAutoUpgradeStrategySetting):
    """已上架版本里，符合当前策略的最新一个。不降级，也不选已下架版本。"""
    matches = []
    for entry in versions:
        if getattr(entry, "status", None) != PluginCatalogStatus.LISTED:
            continue
        if not _is_newer_version(entry.version, current_version):
            continue
        if strategy_setting == TenantPluginAutoUpgradeStrategySetting.FIX_ONLY and not _is_patch_update(
            entry.version, current_version
        ):
            continue
        matches.append(entry)
    if not matches:
        return None
    return max(matches, key=lambda entry: _version(entry.version) or Version("0"))


def _plugin_matches_category(plugin: PluginInstallation, category: str | None) -> bool:
    """Return whether an installed plugin should be checked by a category strategy."""
    if category is None:
        return True

    declaration = getattr(plugin, "declaration", None)
    plugin_category = getattr(declaration, "category", None)
    plugin_category_value = getattr(plugin_category, "value", plugin_category)
    return plugin_category_value == category


def _plugin_in_upgrade_scope(
    plugin: PluginInstallation,
    upgrade_mode: TenantPluginAutoUpgradeMode,
    include_plugins: list[str],
    exclude_plugins: list[str],
    category: str | None,
) -> bool:
    if plugin.source not in (PluginInstallationSource.Marketplace, PluginInstallationSource.Package):
        return False
    if not _plugin_matches_category(plugin, category):
        return False
    if upgrade_mode == TenantPluginAutoUpgradeMode.PARTIAL:
        return plugin.plugin_id in include_plugins
    if upgrade_mode == TenantPluginAutoUpgradeMode.EXCLUDE:
        return plugin.plugin_id not in exclude_plugins
    return upgrade_mode == TenantPluginAutoUpgradeMode.ALL


def _upgrade_marketplace_plugins(
    tenant_id: str,
    plugin_ids: list[tuple[str, str, str]],
    strategy_setting: TenantPluginAutoUpgradeStrategySetting,
) -> None:
    if not plugin_ids:
        return

    manifests = marketplace_batch_fetch_plugin_manifests([plugin_id for plugin_id, _, _ in plugin_ids])
    if not manifests:
        return

    def fix_only_checker(latest_version: str, current_version: str) -> bool:
        latest_version_tuple = tuple(int(val) for val in latest_version.split("."))
        current_version_tuple = tuple(int(val) for val in current_version.split("."))
        if latest_version_tuple[0] == current_version_tuple[0] and latest_version_tuple[1] == current_version_tuple[1]:
            return latest_version_tuple[2] != current_version_tuple[2]
        return False

    version_checker = {
        TenantPluginAutoUpgradeStrategySetting.LATEST: operator.ne,
        TenantPluginAutoUpgradeStrategySetting.FIX_ONLY: fix_only_checker,
    }

    for manifest in manifests:
        for plugin_id, version, original_unique_identifier in plugin_ids:
            if manifest.plugin_id != plugin_id:
                continue
            try:
                if version_checker[strategy_setting](manifest.latest_version, version):
                    click.echo(
                        click.style(
                            f"Upgrade plugin: {original_unique_identifier} -> {manifest.latest_package_identifier}",
                            fg="green",
                        )
                    )
                    # 先把市场包下载进 daemon，再升级。直接调 upgrade_plugin 会因为包不在本地而失败。
                    PluginService.upgrade_plugin_with_marketplace(
                        tenant_id,
                        original_unique_identifier,
                        manifest.latest_package_identifier,
                    )
            except Exception as e:
                click.echo(click.style(f"Error when upgrading plugin: {e}", fg="red"))
            break


def _upgrade_catalog_plugins(
    tenant_id: str,
    plugin_ids: list[tuple[str, str, str]],
    strategy_setting: TenantPluginAutoUpgradeStrategySetting,
) -> None:
    """内部目录插件走已有的版本切换：目标是已上架版本里符合策略的最新一个。"""
    if not plugin_ids:
        return

    service = PluginCatalogService(db)
    for plugin_id, version, original_unique_identifier in plugin_ids:
        org, separator, name = plugin_id.partition("/")
        if not separator or not org or not name:
            continue
        try:
            target = _catalog_upgrade_target(service.list_versions(org, name), version, strategy_setting)
            if target is None:
                continue
            click.echo(
                click.style(
                    f"Upgrade catalog plugin: {original_unique_identifier} -> {org}/{name}@{target.version}",
                    fg="green",
                )
            )
            service.switch_installed_version(tenant_id, target.id, original_unique_identifier)
        except Exception as e:
            click.echo(click.style(f"Error when upgrading catalog plugin: {e}", fg="red"))


@shared_task(queue="plugin")
def process_tenant_plugin_autoupgrade_check_task(
    tenant_id: str,
    strategy_setting: TenantPluginAutoUpgradeStrategySetting,
    upgrade_time_of_day: int,
    upgrade_mode: TenantPluginAutoUpgradeMode,
    exclude_plugins: list[str],
    include_plugins: list[str],
    category: PluginCategory | str | None = None,
):
    try:
        manager = PluginInstaller()
        category_value = _normalize_category(category)

        click.echo(
            click.style(
                f"Checking upgradable plugin for tenant: {tenant_id}, category: {category_value or 'all'}",
                fg="green",
            )
        )

        if strategy_setting == TenantPluginAutoUpgradeStrategySetting.DISABLED:
            return

        click.echo(click.style(f"Upgrade mode: {upgrade_mode}", fg="green"))
        # 指定插件但名单为空时，官方市场原来就不会升级任何人。内部插件沿用同一条规则。
        if upgrade_mode == TenantPluginAutoUpgradeMode.PARTIAL and not include_plugins:
            return

        marketplace_plugins: list[tuple[str, str, str]] = []
        catalog_plugins: list[tuple[str, str, str]] = []
        for plugin in manager.list_plugins(tenant_id):
            if not _plugin_in_upgrade_scope(plugin, upgrade_mode, include_plugins, exclude_plugins, category_value):
                continue
            identity = (plugin.plugin_id, plugin.version, plugin.plugin_unique_identifier)
            if plugin.source == PluginInstallationSource.Marketplace:
                marketplace_plugins.append(identity)
            elif plugin.source == PluginInstallationSource.Package:
                catalog_plugins.append(identity)

        _upgrade_marketplace_plugins(tenant_id, marketplace_plugins, strategy_setting)
        _upgrade_catalog_plugins(tenant_id, catalog_plugins, strategy_setting)

    except Exception as e:
        click.echo(click.style(f"Error when checking upgradable plugin: {e}", fg="red"))
        # traceback.print_exc()
        return
