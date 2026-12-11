"""MCP tools for the offline instruction and intrinsic reference database."""

from __future__ import annotations

from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult
from pydantic import Field

from asm_mcp.mcp.service import Service


def register_reference_tools(server: FastMCP, service: Service) -> None:
    """Register bounded reference queries on the supplied server."""

    @server.tool()
    async def search_intrinsics(
        query: Annotated[str, Field(description="Name or plain-language operation to find.")] = "",
        isa_extensions: Annotated[list[str] | None, Field(
            description="All labels must match, for example SSE2. See list_isa_extensions."
        )] = None,
        input_types: Annotated[list[str] | None, Field(
            description=(
                "All values must match, for example __m128 or float32; element aliases "
                "include uint8 and int8."
            )
        )] = None,
        return_type: Annotated[str | None, Field(description="Exact return type.")] = None,
        vector_width: Annotated[int | None, Field(description="Vector width in bits.")] = None,
        category: Annotated[str | None, Field(description="Exact functional category.")] = None,
        limit: Annotated[int, Field(
            description="Results per page, from 1 to 100.", ge=1, le=100
        )] = 20,
        offset: Annotated[int, Field(
            description="Result offset for the next page.", ge=0, le=1_000_000
        )] = 0,
    ) -> CallToolResult:
        """Search Intel intrinsics; use a result ID with get_intrinsic for full details."""
        return await service.reference(
            "search_intrinsics", query, isa_extensions=isa_extensions or (),
            input_types=input_types or (), return_type=return_type, vector_width=vector_width,
            category=category, limit=limit, offset=offset,
        )

    @server.tool()
    async def get_intrinsic(
        name: Annotated[str, Field(
            description="Full name such as _mm_add_ps, or a stable variant ID from search."
        )],
    ) -> CallToolResult:
        """Get an intrinsic signature, operation, mappings, and provenance."""
        return await service.reference("get_intrinsic", name)

    @server.tool()
    async def search_instructions(
        query: Annotated[str, Field(description="Mnemonic or plain-language operation.")] = "",
        architecture: Annotated[str | None, Field(
            description="Architecture identifier, such as x86_64."
        )] = None,
        mnemonic: Annotated[str | None, Field(description="Exact instruction mnemonic.")] = None,
        isa_extensions: Annotated[list[str] | None, Field(
            description="All labels must match, for example AVX2. See list_isa_extensions."
        )] = None,
        operand_types: Annotated[list[str] | None, Field(
            description=(
                "All values must match across operands, for example register, memory, uint8, "
                "or int8."
            )
        )] = None,
        operand_width: Annotated[int | None, Field(description="Operand width in bits.")] = None,
        vector_width: Annotated[int | None, Field(description="Vector width in bits.")] = None,
        memory_operand: Annotated[bool | None, Field(
            description="Require or exclude memory operands."
        )] = None,
        microarchitecture: Annotated[str | None, Field(
            description=(
                "Only forms measured on this CPU; get names or aliases from "
                "list_microarchitectures."
            )
        )] = None,
        category: Annotated[str | None, Field(description="Exact functional category.")] = None,
        limit: Annotated[int, Field(
            description="Results per page, from 1 to 100.", ge=1, le=100
        )] = 20,
        offset: Annotated[int, Field(
            description="Result offset for the next page.", ge=0, le=1_000_000
        )] = 0,
    ) -> CallToolResult:
        """Find instruction forms; use a result ID with get_instruction for exact-form details."""
        return await service.reference(
            "search_instructions", query, architecture=architecture, mnemonic=mnemonic,
            isa_extensions=isa_extensions or (), operand_types=operand_types or (),
            operand_width=operand_width, vector_width=vector_width,
            memory_operand=memory_operand, microarchitecture=microarchitecture,
            category=category, limit=limit, offset=offset,
        )

    @server.tool()
    async def get_instruction(
        identifier: Annotated[str, Field(
            description="Stable ID or XED form selects a form; a mnemonic can return many forms."
        )],
        limit: Annotated[int, Field(
            description="Maximum forms, from 1 to 100.", ge=1, le=100
        )] = 20,
        offset: Annotated[int, Field(
            description="Form offset for the next page.", ge=0, le=1_000_000
        )] = 0,
    ) -> CallToolResult:
        """Get operand details and mappings; prefer a stable form ID for one exact form."""
        return await service.reference("get_instruction", identifier, limit=limit, offset=offset)

    @server.tool()
    async def get_performance(
        identifier: Annotated[str, Field(
            description="Stable ID or XED form selects a form; a mnemonic can return many forms."
        )],
        microarchitecture: Annotated[str, Field(
            description="CPU source name or alias from list_microarchitectures."
        )],
        limit: Annotated[int, Field(
            description="Maximum forms, from 1 to 100.", ge=1, le=100
        )] = 20,
        offset: Annotated[int, Field(
            description="Form offset for the next page.", ge=0, le=1_000_000
        )] = 0,
    ) -> CallToolResult:
        """Get per-form measurements in cycles for one CPU; no other CPU is substituted."""
        return await service.reference(
            "get_performance", identifier, microarchitecture, limit=limit, offset=offset,
        )

    @server.tool()
    async def compare_performance(
        identifier: Annotated[str, Field(
            description="Stable ID or XED form selects a form; a mnemonic can return many forms."
        )],
        microarchitectures: Annotated[list[str], Field(
            description="One to 16 names or aliases from list_microarchitectures."
        )],
        limit: Annotated[int, Field(
            description="Maximum forms per CPU, from 1 to 100.", ge=1, le=100
        )] = 20,
        offset: Annotated[int, Field(
            description="Form offset for the next page.", ge=0, le=1_000_000
        )] = 0,
    ) -> CallToolResult:
        """Compare available measurement records; missing CPU data stays missing."""
        return await service.reference(
            "compare_performance", identifier, microarchitectures,
            limit=limit, offset=offset,
        )

    @server.tool()
    async def get_cpu_features(
        microarchitecture: Annotated[str, Field(
            description="CPU source name or alias from list_microarchitectures."
        )],
    ) -> CallToolResult:
        """Report authoritative CPU features separately from measured-form evidence."""
        return await service.reference("get_cpu_features", microarchitecture)

    @server.tool()
    async def list_microarchitectures() -> CallToolResult:
        """List CPU names with measurement coverage; use a name or alias in performance tools."""
        return await service.reference("list_microarchitectures")

    @server.tool()
    async def list_isa_extensions() -> CallToolResult:
        """List ISA labels present in imported instruction and intrinsic records."""
        return await service.reference("list_isa_extensions")
