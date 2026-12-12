"""MCP adapters for the bounded local toolchain."""

from __future__ import annotations

from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult
from pydantic import BaseModel, ConfigDict, Field

from .service import Service

Syntax = Literal["intel", "att"]
Compiler = Literal["gcc", "clang", "g++", "clang++"]
Optimization = Literal["O0", "O1", "O2", "O3", "Os", "Oz", "Og", "Ofast"]
Language = Literal["c", "c++"]
Output = Literal["assembly", "object", "disassembly"]
_MAX_HEX_CHARS = 900_000


class CompilerConfig(BaseModel):
    """One compiler setup for a comparison."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(max_length=32)] = "compiler"
    compiler: Compiler = "gcc"
    language: Annotated[
        Language | None, Field(description="Defaults to the compiler language.")
    ] = None
    standard: Annotated[str | None, Field(max_length=16)] = None
    optimization: Optimization = "O2"
    cpu: Annotated[str, Field(max_length=64)] = "x86-64"
    features: Annotated[list[Annotated[str, Field(max_length=64)]], Field(max_length=64)] = (
        Field(default_factory=list)
    )
    version: Annotated[int | None, Field(ge=1, le=99)] = None


def _decode_hex(data_hex: str) -> bytes:
    """Decode compact hex and return a clear argument error on malformed input."""
    try:
        return bytes.fromhex(data_hex)
    except ValueError as error:
        raise ValueError("data_hex must contain unspaced hexadecimal bytes") from error


def register_toolchain_tools(server: FastMCP, service: Service) -> None:
    """Register toolchain operations on a FastMCP server."""

    @server.tool(description="List installed compiler toolchains and versions.")
    async def list_compilers() -> CallToolResult:
        from asm_mcp.toolchain.discovery import list_tools

        def compilers() -> dict[str, object]:
            return {"compilers": [tool for tool in list_tools()
                                  if tool["name"] in {"gcc", "clang", "g++", "clang++"}]}

        return await service.call(compilers)

    @server.tool(description="List supported architectures and CPU targets.")
    async def list_targets(
        architecture: Literal["x86_64"] = "x86_64",
    ) -> CallToolResult:
        from asm_mcp.toolchain.targets import list_targets as operation

        return await service.call(operation, architecture=architecture, runner=service.runner)

    @server.tool(description=(
        'Compile C/C++ to assembly by default. Use outputs=["object"] to get object_hex; '
        'pass object_hex as inspect_object.data_hex. Use g++ or clang++ for C++.'
    ))
    async def compile(
        source: Annotated[str, Field(max_length=100_000)],
        compiler: Compiler = "gcc",
        language: Annotated[
            Language | None, Field(description="Defaults to C++ for g++ or clang++, else C.")
        ] = None,
        optimization: Optimization = "O2",
        cpu: Annotated[str, Field(max_length=64)] = "x86-64",
        syntax: Syntax = "intel",
        outputs: Annotated[list[Output], Field(max_length=3)] = Field(
            default_factory=lambda: ["assembly"]
        ),
        standard: Annotated[str | None, Field(max_length=16)] = None,
        version: Annotated[int | None, Field(ge=1, le=99)] = None,
        features: Annotated[
            list[Annotated[str, Field(max_length=64)]], Field(max_length=64)
        ] = Field(default_factory=list),
    ) -> CallToolResult:
        from asm_mcp.toolchain.compiler import compile_source

        def run_compile() -> dict[str, object]:
            result = compile_source(
                source, compiler=compiler, language=language, optimization=optimization,
                cpu=cpu, syntax=syntax, outputs=tuple(outputs),
                standard=standard, version=version, features=tuple(features),
                runner=service.runner,
            )
            if "object" in result:
                result["object_hex"] = result.pop("object").hex()
            if "disassembly" in result:
                result["disassembly"].pop("disassembly", None)
            return result

        return await service.call(run_compile)

    @server.tool(description=(
        "Assemble restricted x86-64 text. Reuse object_hex as data_hex with "
        "inspect_object or disassemble(input_format='elf')."
    ))
    async def assemble(
        source: Annotated[str, Field(max_length=32_000)], syntax: Syntax = "intel",
        cpu: Annotated[str, Field(max_length=64)] = "x86-64",
        features: Annotated[
            list[Annotated[str, Field(max_length=64)]], Field(max_length=64)
        ] = Field(default_factory=list),
    ) -> CallToolResult:
        from asm_mcp.toolchain.assembler import assemble

        def run_assemble() -> dict[str, object]:
            result = assemble(
                source, syntax=syntax, cpu=cpu, features=tuple(features),
                runner=service.runner,
            )
            result["object_hex"] = result.pop("object").hex()
            return result

        return await service.call(run_assemble)

    @server.tool(description=(
        "Disassemble compact data_hex. Set input_format='elf' for object_hex from "
        "assemble or compile."
    ))
    async def disassemble(
        data_hex: Annotated[
            str, Field(max_length=_MAX_HEX_CHARS, pattern=r"^(?:[0-9A-Fa-f]{2})*$")
        ],
        input_format: Literal["raw", "elf"] = "raw",
        syntax: Syntax = "intel",
        offset: Annotated[int, Field(ge=0, le=18_446_744_073_709_551_615)] = 0,
    ) -> CallToolResult:
        from asm_mcp.toolchain.disassembler import disassemble_object, disassemble_raw

        def run_disassembly() -> dict[str, object]:
            data = _decode_hex(data_hex)
            if input_format == "raw":
                return disassemble_raw(data, syntax=syntax, offset=offset, runner=service.runner)
            if offset:
                raise ValueError("offset only applies to raw inputs")
            result = disassemble_object(data, syntax=syntax, runner=service.runner)
            result.pop("disassembly", None)
            return result

        return await service.call(run_disassembly)

    @server.tool(description="Inspect ELF object data_hex from assemble or compile.")
    async def inspect_object(
        data_hex: Annotated[
            str, Field(max_length=_MAX_HEX_CHARS, pattern=r"^(?:[0-9A-Fa-f]{2})*$")
        ],
    ) -> CallToolResult:
        from asm_mcp.toolchain.object_inspection import inspect_object as operation

        return await service.call(lambda: operation(_decode_hex(data_hex), runner=service.runner))

    @server.tool(description="Encode an instruction; reuse data_hex with decode_instruction.")
    async def encode_instruction(
        instruction: Annotated[str, Field(max_length=256)], syntax: Syntax = "intel",
        cpu: Annotated[str, Field(max_length=64)] = "x86-64",
        features: Annotated[
            list[Annotated[str, Field(max_length=64)]], Field(max_length=64)
        ] = Field(default_factory=list),
    ) -> CallToolResult:
        from asm_mcp.toolchain.assembler import encode_instruction as operation

        def encode() -> dict[str, str]:
            data = operation(
                instruction, syntax=syntax, cpu=cpu, features=tuple(features),
                runner=service.runner,
            )
            return {"data_hex": data.hex()}

        return await service.call(encode)

    @server.tool(description="Decode one x86-64 instruction from at most 15 hex bytes.")
    async def decode_instruction(
        data_hex: Annotated[
            str, Field(max_length=30, pattern=r"^(?:[0-9A-Fa-f]{2})+$")
        ],
        syntax: Syntax = "intel",
        offset: Annotated[int, Field(ge=0, le=18_446_744_073_709_551_615)] = 0,
    ) -> CallToolResult:
        from asm_mcp.toolchain.disassembler import decode_instruction as operation

        return await service.call(
            lambda: operation(
                _decode_hex(data_hex), syntax=syntax, offset=offset, runner=service.runner,
            ),
        )

    @server.tool(description=(
        "Compare instruction counts and selection for two C/C++ compiler configurations. "
        "Use compile to retrieve generated assembly."
    ))
    async def compare_compilation(
        source: Annotated[str, Field(max_length=100_000)],
        config_a: CompilerConfig = CompilerConfig(name="a", compiler="gcc"),
        config_b: CompilerConfig = CompilerConfig(name="b", compiler="clang"),
        analyze_cpu: Annotated[str | None, Field(max_length=64)] = None,
    ) -> CallToolResult:
        from asm_mcp.analysis.comparison import compare_compilers

        configs = [config_a.model_dump(exclude_none=True), config_b.model_dump(exclude_none=True)]

        def run_comparison() -> dict[str, object]:
            result = compare_compilers(
                source, configs, analyze_cpu=analyze_cpu, runner=service.runner,
            )
            for config in result["configurations"]:
                config.pop("assembly", None)
            return result

        return await service.call(run_comparison)
