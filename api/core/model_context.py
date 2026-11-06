from collections.abc import Mapping
from contextvars import ContextVar

_credit_usage_metadata: ContextVar[dict[str, object] | None] = ContextVar(
    "credit_usage_metadata",
    default=None,
)


def get_credit_usage_metadata() -> Mapping[str, object] | None:
    return _credit_usage_metadata.get()
