"""MCP adapters for static assembly analysis."""

from __future__ import annotations

from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult
from pydantic import BaseModel, Field

from .service import Service

Syntax = Literal["intel", "att"]
McaView = Literal[
    "instruction_info", "resource_pressure", "timeline", "bottlenecks",
    "dispatch_stats", "scheduler_stats",
]


class DecodedInstruction(BaseModel):
    mnemonic: Annotated[str, Field(max_length=32)]
    operands: Annotated[str, Field(max_length=512)] = ""
    bytes: Annotated[str | None, Field(max_length=30)] = None


def register_analysis_tools(server: FastMCP, service: Service) -> None:
    """Register static analysis operations on a FastMCP server."""

    @server.tool(description=(
        "Analyze x86-64 assembly with LLVM MCA. Supported include views: instruction_info, "
        "resource_pressure, timeline, bottlenecks, dispatch_stats, scheduler_stats."
    ))
    async def analyze_assembly(
        assembly: Annotated[str, Field(max_length=32_000)],
        cpu: Annotated[str, Field(max_length=64)] = "skylake",
        syntax: Syntax = "intel",
        iterations: Annotated[int, Field(ge=1, le=10_000)] = 100,
        include: Annotated[list[McaView], Field(max_length=6)] = Field(
            default_factory=lambda: ["instruction_info", "resource_pressure"]
        ),
    ) -> CallToolResult:
        from asm_mcp.analysis.llvm_mca import analyze_assembly as operation

        return await service.call(
            operation, assembly, cpu=cpu, syntax=syntax, iterations=iterations,
            include=tuple(include),
            runner=service.runner,
        )

    @server.tool(description=(
        "Compare assembly versions. Set analyze_cpu='skylake' for LLVM MCA estimates."
    ))
    async def compare_assembly(
        before: Annotated[str, Field(max_length=32_000)],
        after: Annotated[str, Field(max_length=32_000)],
        cpu: Annotated[str, Field(max_length=64)] = "x86-64",
        syntax: Syntax = "intel",
        analyze_cpu: Annotated[str | None, Field(max_length=64)] = None,
        iterations: Annotated[int, Field(ge=1, le=10_000)] = 100,
    ) -> CallToolResult:
        from asm_mcp.analysis.comparison import compare_assembly as operation

        return await service.call(
            operation, before, after, cpu=cpu, syntax=syntax, analyze_cpu=analyze_cpu,
            iterations=iterations, runner=service.runner,
        )

    @server.tool(description=(
        "Count and classify instructions. Supply assembly text or the instructions list "
        "from disassemble."
    ))
    async def instruction_census(
        assembly: Annotated[str | None, Field(max_length=32_000)] = None,
        instructions: Annotated[list[DecodedInstruction] | None, Field(max_length=2048)] = None,
        cpu: Annotated[str, Field(max_length=64)] = "x86-64",
        syntax: Syntax = "intel",
    ) -> CallToolResult:
        from asm_mcp.analysis.instruction_census import instruction_census as operation
        from asm_mcp.mcp.service import tool_error

        if (assembly is None) == (instructions is None):
            return tool_error(
                "invalid_argument", "Provide exactly one of assembly and instructions.",
            )
        source = assembly if instructions is None else [item.model_dump() for item in instructions]
        run = service.with_reference if service.settings.database.is_file() else service.call
        return await run(operation, source, cpu=cpu, syntax=syntax, runner=service.runner)
