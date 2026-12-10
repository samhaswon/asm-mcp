"""Offline x86 reference, compiler, assembly, and static analysis tools."""

from asm_mcp.analysis.comparison import compare_assembly, compare_compilers
from asm_mcp.analysis.instruction_census import instruction_census
from asm_mcp.analysis.llvm_mca import analyze_assembly
from asm_mcp.errors import ReferenceError, ToolchainError
from asm_mcp.reference.build import build_database, validate_dataset
from asm_mcp.reference.database import ReferenceDatabase
from asm_mcp.toolchain.assembler import assemble, encode_instruction, validate_assembly
from asm_mcp.toolchain.compiler import compile_source
from asm_mcp.toolchain.discovery import list_tools
from asm_mcp.toolchain.disassembler import (
    decode_instruction,
    disassemble_object,
    disassemble_raw,
)
from asm_mcp.toolchain.object_inspection import inspect_object
from asm_mcp.toolchain.subprocesses import ToolLimits, ToolRunner
from asm_mcp.toolchain.targets import list_targets

__all__ = [
    "ReferenceDatabase",
    "ReferenceError",
    "ToolLimits",
    "ToolRunner",
    "ToolchainError",
    "analyze_assembly",
    "assemble",
    "build_database",
    "compare_assembly",
    "compare_compilers",
    "compile_source",
    "decode_instruction",
    "disassemble_object",
    "disassemble_raw",
    "encode_instruction",
    "inspect_object",
    "instruction_census",
    "list_targets",
    "list_tools",
    "validate_assembly",
    "validate_dataset",
]
