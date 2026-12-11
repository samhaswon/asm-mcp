"""Shared execution, reference snapshots, and result limits for MCP tools."""

from collections.abc import Callable
from functools import partial
import json
import logging
from typing import Any

import anyio
from mcp.types import CallToolResult, TextContent

from asm_mcp.errors import ReferenceError, ToolchainError
from asm_mcp.mcp.settings import Settings
from asm_mcp.reference.database import ReferenceDatabase
from asm_mcp.toolchain.subprocesses import ToolRunner

_LOG = logging.getLogger(__name__)


def _encode(value: Any) -> str:
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(f"unsupported tool result type {type(value).__name__}")


def _result(data: dict[str, Any], *, is_error: bool = False) -> CallToolResult:
    text = json.dumps(data, separators=(",", ":"), ensure_ascii=True, default=_encode,
                      allow_nan=False)
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structuredContent=json.loads(text),
        isError=is_error,
    )


def tool_error(code: str, message: str) -> CallToolResult:
    return _result({"error": {"code": code, "message": message}}, is_error=True)


class Service:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.runner = ToolRunner(settings.tool_limits)
        self._limiter = anyio.CapacityLimiter(settings.max_concurrent_tools)

    def _execute(self, function: Callable[..., Any], args: tuple[Any, ...],
                 kwargs: dict[str, Any]) -> CallToolResult:
        try:
            value = function(*args, **kwargs)
            if isinstance(value, CallToolResult):
                result = value
            else:
                result = _result(value if isinstance(value, dict) else {"results": value})
            if len(result.content[0].text) > self.settings.max_result_bytes:
                return tool_error(
                    "result_too_large",
                    "Result exceeds the server limit. Use a smaller input or narrower output.",
                )
            return result
        except ReferenceError as error:
            return tool_error("reference_error", str(error)[:2048])
        except ToolchainError as error:
            return tool_error("toolchain_error", str(error)[:2048])
        except ValueError as error:
            return tool_error("invalid_argument", str(error)[:2048])
        except Exception:
            _LOG.error("Tool failed unexpectedly")
            return tool_error("internal_error", "Tool failed unexpectedly.")

    async def call(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> CallToolResult:
        return await anyio.to_thread.run_sync(
            partial(self._execute, function, args, kwargs), limiter=self._limiter,
        )

    async def with_reference(
        self, function: Callable[..., Any], *args: Any, **kwargs: Any,
    ) -> CallToolResult:
        def query() -> Any:
            with ReferenceDatabase(self.settings.database) as db:
                return function(*args, reference=db, **kwargs)

        return await self.call(query)

    async def reference(self, method: str, *args: Any, **kwargs: Any) -> CallToolResult:
        def query(*, reference: ReferenceDatabase) -> Any:
            return getattr(reference, method)(*args, **kwargs)

        return await self.with_reference(query)
