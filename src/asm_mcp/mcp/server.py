"""Stateless MCP transport and operator-configured access controls."""

from dataclasses import replace
from hmac import compare_digest
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import CallToolResult, Tool, ToolAnnotations
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
import uvicorn

from asm_mcp.mcp.analysis_tools import register_analysis_tools
from asm_mcp.mcp.egress import restrict_egress
from asm_mcp.mcp.reference_tools import register_reference_tools
from asm_mcp.mcp.service import Service, tool_error
from asm_mcp.mcp.settings import Settings
from asm_mcp.mcp.toolchain_tools import register_toolchain_tools
from asm_mcp.reference.database import ReferenceDatabase
from asm_mcp.toolchain.discovery import list_tools
from asm_mcp.toolchain.targets import list_targets

_INSTRUCTIONS = (
    "Offline x86-64 reference and static analysis. Search results contain form IDs. "
    "Pass a form ID from search_instructions or get_instruction to get_performance for "
    "one specific operand form. Throughput is reciprocal throughput in cycles per instruction. "
    "Use analyze_assembly for LLVM scheduling estimates and get_performance for uops.info data. "
    "Pass source text directly and machine code or ELF objects as hex strings."
)
_READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False,
)


class _Server(FastMCP):
    async def list_tools(self) -> list[Tool]:
        tools = await super().list_tools()
        for tool in tools:
            tool.inputSchema = {**tool.inputSchema, "additionalProperties": False}
            if tool.annotations is None:
                tool.annotations = _READ_ONLY
        return tools

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> CallToolResult:
        tools = {tool.name: tool for tool in await self.list_tools()}
        tool = tools.get(name)
        if tool is None:
            return tool_error("unknown_tool", "Unknown tool. Call tools/list for available tools.")
        missing = set(tool.inputSchema.get("required", ())) - arguments.keys()
        if missing:
            fields = ", ".join(sorted(missing))
            return tool_error("invalid_argument", f"Missing arguments: {fields}")
        unexpected = arguments.keys() - tool.inputSchema.get("properties", {}).keys()
        if unexpected:
            expected = ", ".join(tool.inputSchema.get("properties", {})) or "(none)"
            return tool_error("invalid_argument", f"Accepted arguments: {expected}")
        validator = Draft202012Validator(tool.inputSchema)
        if error := next(validator.iter_errors(arguments), None):
            field = ".".join(str(part) for part in error.absolute_path)
            return tool_error(
                "invalid_argument",
                f"Invalid value for {field or 'arguments'} ({error.validator}). "
                "Check the tool schema for accepted values.",
            )
        try:
            return await super().call_tool(name, arguments)
        except ToolError:
            return tool_error("invalid_argument", "Tool arguments failed validation.")


def _tool_metadata(server: FastMCP, service: Service) -> None:
    @server.tool()
    async def get_server_info() -> CallToolResult:
        """Identify ASM-MCP, its supported transports and its tool request limits."""
        def info() -> dict[str, Any]:
            try:
                software_version = version("asm-mcp")
            except PackageNotFoundError:
                software_version = "0.1.0"
            settings = service.settings
            return {
                "name": "asm-mcp",
                "version": software_version,
                "architecture": "x86_64",
                "transports": ["streamable-http", "stdio"],
                "binary_encoding": "hex",
                "mcp_endpoint": "/mcp",
                "request_limit_bytes": settings.max_request_bytes,
                "result_limit_bytes": settings.max_result_bytes,
            }

        return await service.call(info)

    @server.tool()
    async def get_dataset_info() -> CallToolResult:
        """Report installed dataset versions and checksums. An empty list means no snapshot."""
        def info() -> dict[str, Any]:
            if not service.settings.database.is_file():
                return {"datasets": []}
            with ReferenceDatabase(service.settings.database) as reference:
                return {"datasets": reference.dataset_info()}

        return await service.call(info)

    @server.tool()
    async def get_toolchain_info() -> CallToolResult:
        """Report the availability and exact installed versions of compilers and LLVM tools."""
        return await service.call(lambda: {"tools": list_tools()})

    @server.tool()
    async def get_supported_targets() -> CallToolResult:
        """Report x86-64 LLVM CPU and feature names and installed reference dataset coverage."""
        def info() -> dict[str, Any]:
            data = []
            if service.settings.database.is_file():
                with ReferenceDatabase(service.settings.database) as reference:
                    data = [item["source"] for item in reference.dataset_info()]
            tools = {tool["name"]: tool["available"] for tool in list_tools()}
            target = list_targets(runner=service.runner) if tools["llvm-mc"] else None
            return {"architecture": "x86_64", "llvm_assembly_target": target,
                    "llvm_mca_available": tools["llvm-mca"], "reference_datasets": data}

        return await service.call(info)


def create_server(settings: Settings | None = None) -> FastMCP:
    """
    Create an SDK server with the project's tools registered.

    :param settings: Optional settings instead of the operator's environment.
    :return: The configured MCP server.
    """
    selected = settings or Settings.from_env()
    server = _Server(
        "asm-mcp", instructions=_INSTRUCTIONS, host=selected.host, port=selected.port,
        stateless_http=True, json_response=True, log_level="WARNING",
        streamable_http_path="/mcp", max_request_body_size=selected.max_request_bytes,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=list(selected.allowed_hosts),
            allowed_origins=list(selected.allowed_origins),
        ),
    )
    service = Service(selected)
    register_reference_tools(server, service)
    register_toolchain_tools(server, service)
    register_analysis_tools(server, service)
    _tool_metadata(server, service)
    return server


def create_app(settings: Settings | None = None) -> ASGIApp:
    """
    Create the Streamable HTTP application, including configured bearer authentication.

    :param settings: Optional settings instead of the operator's environment.
    :return: The ASGI app. A production worker must install the egress filter before serving.
    """
    selected = settings or Settings.from_env()
    app = create_server(selected).streamable_http_app()
    if selected.bearer_token is None:
        return app
    token = selected.bearer_token.encode("ascii")

    async def authenticated(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            values = [value for key, value in scope["headers"] if key == b"authorization"]
            parts = values[0].split(b" ", 1) if len(values) == 1 else []
            if (len(parts) != 2 or parts[0].lower() != b"bearer"
                    or not compare_digest(parts[1].lstrip(b" "), token)):
                response = JSONResponse(
                    {"error": "Bearer authentication required."}, status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
                await response(scope, receive, send)
                return
        await app(scope, receive, send)

    return authenticated


def run_server(transport: str, *, database: Path | None = None, host: str | None = None,
               port: int | None = None) -> None:
    """
    Apply the inherited egress policy and start the operator-selected transport.

    :param transport: stdio or streamable-http.
    :param database: Optional reference database override.
    :param host: Optional HTTP listen address.
    :param port: Optional HTTP listen port.
    """
    settings = Settings.from_env()
    settings = replace(
        settings, database=database or settings.database, host=host or settings.host,
        port=port if port is not None else settings.port,
    )
    if not 1 <= settings.port <= 65535:
        raise ValueError("port must be between 1 and 65535")
    if transport == "stdio":
        server = create_server(settings)
        restrict_egress()
        server.run("stdio")
    elif transport == "streamable-http":
        app = create_app(settings)
        restrict_egress()
        uvicorn.run(
            app, host=settings.host, port=settings.port, log_level="warning", access_log=False,
            proxy_headers=False, limit_concurrency=max(16, settings.max_concurrent_tools * 4),
            timeout_keep_alive=5,
        )
    else:
        raise ValueError("transport must be stdio or streamable-http")
