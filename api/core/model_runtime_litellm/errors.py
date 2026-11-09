"""litellm 异常族 → graphon InvokeError 族的语义映射。

与 Node 侧 model_proxy 的 `_map_provider_error` 同语义词典（429→限流、401→鉴权、
400→请求错误、503/529→上游不可用、超时→连接错误），只是目标异常族不同：
Node 面要 HTTP 错误码，console 消费面要 graphon `InvokeError`（`AIModel._transform_invoke_error`
会对这些类型保持原义，不再二次包装语义）。
"""

from __future__ import annotations

import litellm

from graphon.model_runtime.errors.invoke import (
    InvokeAuthorizationError,
    InvokeBadRequestError,
    InvokeConnectionError,
    InvokeError,
    InvokeRateLimitError,
    InvokeServerUnavailableError,
)

_MAPPINGS: tuple[tuple[type[Exception], type[InvokeError]], ...] = (
    (litellm.RateLimitError, InvokeRateLimitError),
    (litellm.AuthenticationError, InvokeAuthorizationError),
    (litellm.PermissionDeniedError, InvokeAuthorizationError),
    (litellm.ContextWindowExceededError, InvokeBadRequestError),
    (litellm.BadRequestError, InvokeBadRequestError),
    (litellm.Timeout, InvokeConnectionError),
    (litellm.APIConnectionError, InvokeConnectionError),
    (litellm.ServiceUnavailableError, InvokeServerUnavailableError),
    (litellm.InternalServerError, InvokeServerUnavailableError),
)


def map_litellm_invoke_error(error: Exception) -> InvokeError:
    """Normalize a litellm-side failure into the graphon InvokeError family."""
    if isinstance(error, InvokeError):
        return error
    if isinstance(error, TimeoutError):
        return InvokeConnectionError(description="model provider request timed out")
    for upstream_type, invoke_type in _MAPPINGS:
        if isinstance(error, upstream_type):
            return invoke_type(description=str(error))
    status = getattr(error, "status_code", None)
    if status == 529:
        # 与 model_proxy 同语义：529 视为上游过载。
        return InvokeServerUnavailableError(description="model provider is overloaded")
    return InvokeError(description=f"model provider request failed: {error}")
