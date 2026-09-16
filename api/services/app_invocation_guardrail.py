"""Business-neutral App invocation concurrency guardrail."""

from __future__ import annotations

from dataclasses import dataclass

from configs import dify_config
from core.app.features.rate_limiting import RateLimit
from models.model import App


@dataclass
class AppInvocationLease:
    """One App concurrency slot whose release is safe to call repeatedly."""

    rate_limit: RateLimit
    request_id: str
    _released: bool = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        self.rate_limit.exit(self.request_id)


class AppInvocationGuardrail:
    """Acquire the existing App-scoped active-request limit without an execution engine."""

    @classmethod
    def acquire(cls, app: App) -> AppInvocationLease:
        rate_limit = RateLimit(str(app.id), cls.max_active_requests(app))
        request_id = rate_limit.enter(RateLimit.gen_request_key())
        return AppInvocationLease(rate_limit=rate_limit, request_id=request_id)

    @staticmethod
    def max_active_requests(app: App) -> int:
        app_limit = app.max_active_requests or dify_config.APP_DEFAULT_ACTIVE_REQUESTS
        config_limit = dify_config.APP_MAX_ACTIVE_REQUESTS
        limits = [limit for limit in (app_limit, config_limit) if limit > 0]
        return min(limits) if limits else 0
