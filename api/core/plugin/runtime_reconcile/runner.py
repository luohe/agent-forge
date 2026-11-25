"""启动进度日志。daemon 没起来就中止，单个插件失败不中止。"""

from __future__ import annotations

from collections.abc import Callable

from core.plugin.runtime_reconcile.reconcile import LOG_PREFIX, DaemonUnreachableError

Log = Callable[[str], None]
Probe = Callable[[], bool]


def execute(
    *,
    probe: Probe,
    sleep: Callable[[], None],
    max_attempts: int,
    reconcile: Callable[[], None],
    log: Log,
) -> int:
    log(f"{LOG_PREFIX} start")
    ready = False
    for attempt in range(1, max_attempts + 1):
        log(f"{LOG_PREFIX} waiting daemon attempt={attempt}")
        try:
            ready = bool(probe())
        except Exception:
            ready = False
        if ready:
            break
        if attempt == max_attempts:
            log(f"{LOG_PREFIX} abort reason=daemon-unreachable")
            return 1
        sleep()
    try:
        reconcile()
    except DaemonUnreachableError:
        log(f"{LOG_PREFIX} abort reason=daemon-unreachable")
        return 1
    return 0
