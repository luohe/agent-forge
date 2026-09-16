"""Business-neutral App invocation concurrency guardrail."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from configs import dify_config
from core.app.features.rate_limiting import RateLimit
from enums.quota_type import QuotaType
from models.model import App
from services.errors.app import QuotaExceededError
from services.errors.llm import InvokeRateLimitError
from services.quota_service import QuotaCharge, QuotaService, unlimited


@dataclass
class AppInvocationLease:
    """One App concurrency slot whose release is safe to call repeatedly."""

    rate_limit: RateLimit
    request_id: str
    quota_charge: QuotaCharge
    _released: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _refresh_stop: threading.Event = field(default_factory=threading.Event, repr=False)
    _refresh_thread: threading.Thread | None = field(default=None, repr=False)

    def start_refresh(self, interval_seconds: float = 60.0) -> None:
        if self.request_id == RateLimit._UNLIMITED_REQUEST_ID:
            return
        with self._lock:
            if self._released or self._refresh_thread is not None:
                return
            self._refresh_thread = threading.Thread(
                target=self._refresh_loop,
                args=(interval_seconds,),
                name=f"app-invocation-lease-{self.request_id}",
                daemon=True,
            )
            self._refresh_thread.start()

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
            refresh_thread = self._refresh_thread
            self._refresh_stop.set()
        if refresh_thread is not None and refresh_thread is not threading.current_thread():
            refresh_thread.join(timeout=1.0)
        self.rate_limit.exit(self.request_id)

    def refresh(self) -> None:
        with self._lock:
            if self._released or self.request_id == RateLimit._UNLIMITED_REQUEST_ID:
                return
            self.rate_limit.touch(self.request_id)

    def _refresh_loop(self, interval_seconds: float) -> None:
        while not self._refresh_stop.wait(interval_seconds):
            self.refresh()


class AppInvocationGuardrail:
    """Acquire the existing App-scoped active-request limit without an execution engine."""

    @classmethod
    def acquire(cls, app: App) -> AppInvocationLease:
        quota_charge = unlimited()
        if dify_config.BILLING_ENABLED:
            try:
                quota_charge = QuotaService.reserve(QuotaType.WORKFLOW, app.tenant_id)
            except QuotaExceededError as error:
                raise InvokeRateLimitError(f"Agent execution quota limit reached for tenant {app.tenant_id}") from error

        rate_limit = RateLimit(app.id, cls.max_active_requests(app))
        try:
            request_id = rate_limit.enter(RateLimit.gen_request_key())
            quota_charge.commit()
        except Exception:
            quota_charge.refund()
            raise
        return AppInvocationLease(rate_limit=rate_limit, request_id=request_id, quota_charge=quota_charge)

    @staticmethod
    def max_active_requests(app: App) -> int:
        app_limit = app.max_active_requests or dify_config.APP_DEFAULT_ACTIVE_REQUESTS
        config_limit = dify_config.APP_MAX_ACTIVE_REQUESTS
        limits = [limit for limit in (app_limit, config_limit) if limit > 0]
        return min(limits) if limits else 0
