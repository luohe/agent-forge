"""Bounded JSON response reading shared by Node-to-Runner tool transports."""

from __future__ import annotations

import json
from typing import Any

import aiohttp

DEFAULT_MAX_RESPONSE_BYTES = 32 * 1024 * 1024
_READ_CHUNK_BYTES = 64 * 1024


class ResponseTooLargeError(ValueError):
    """The upstream body exceeded the bounded in-memory transport budget."""


async def read_bounded_json(response: aiohttp.ClientResponse, max_bytes: int) -> Any:
    """Read and decode one JSON body without unbounded response materialization."""
    if response.content_length is not None and response.content_length > max_bytes:
        raise ResponseTooLargeError(response_size_error(max_bytes))
    body = bytearray()
    async for chunk in response.content.iter_chunked(_READ_CHUNK_BYTES):
        if len(body) + len(chunk) > max_bytes:
            raise ResponseTooLargeError(response_size_error(max_bytes))
        body.extend(chunk)
    return json.loads(bytes(body).decode(response.charset or "utf-8"))


def response_size_error(max_bytes: int) -> str:
    return f"tool response exceeds the {max_bytes}-byte transport limit; narrow the query with filters or pagination"
