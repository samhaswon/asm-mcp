"""Inspect x86-64 ELF object files with LLVM readobj."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from asm_mcp.errors import ToolchainError
from asm_mcp.toolchain.disassembler import MAX_BINARY_SIZE, disassemble_object

if TYPE_CHECKING:
    from asm_mcp.toolchain.subprocesses import ToolRunner


def inspect_object(
    data: bytes, runner: ToolRunner | None = None
) -> dict[str, object]:
    """
    Return structured sections, symbols and relocations for an ELF object.

    :param data: ELF object bytes, limited to four MiB.
    :returns: Object header, section, symbol, relocation and code summaries.
    :raises ValueError: If the input is invalid or not x86-64 ELF.
    :raises ToolchainError: If LLVM readobj is unavailable or fails.
    """
    _validate(data)
    if runner is None:
        from asm_mcp.toolchain.subprocesses import ToolRunner

        runner = ToolRunner()
    with runner.workspace() as directory:
        Path(directory, "input.o").write_bytes(data)
        result = runner.run(
            "llvm-readobj",
            ["--elf-output-style=JSON", "--file-header", "--sections", "--symbols",
             "--relocations", "--expand-relocs", "input.o"],
            directory=directory,
        )
    try:
        parsed = json.loads(result.stdout.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise ToolchainError("LLVM readobj returned malformed JSON") from exc
    raw = parsed[0] if isinstance(parsed, list) and parsed else parsed
    if not isinstance(raw, dict):
        raise ToolchainError("LLVM readobj returned an unrecognized object report")
    header = raw.get("ElfHeader", raw.get("FileHeader", {}))
    sections = raw.get("Sections", [])
    symbols = raw.get("Symbols", [])
    relocations = raw.get("Relocations", [])
    disassembly = disassemble_object(data, runner=runner)
    code_sections = [section for section in sections if _is_executable(section)]
    return {
        "format": "ELF",
        "architecture": "x86_64",
        "header": header,
        "file_summary": raw.get("FileSummary", {}),
        "tool": result.tool.name,
        "version": result.tool.version,
        "sections": sections,
        "symbols": symbols,
        "relocations": relocations,
        "code_size": sum(
            _number(section.get("Section", section).get("Size", 0))
            for section in code_sections
        ),
        "instruction_count": len(disassembly["instructions"]),
    }


def _validate(data: bytes) -> None:
    if not isinstance(data, bytes) or len(data) > MAX_BINARY_SIZE:
        raise ValueError("data must be bytes no larger than 4 MiB")
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise ValueError("input must be an ELF object")
    if data[4] != 2 or data[5] != 1:
        raise ValueError("only 64-bit little-endian ELF objects are supported")
    if int.from_bytes(data[18:20], "little") != 62:
        raise ValueError("only x86-64 ELF objects are supported")


def _number(value: object) -> int:
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value, 0)
        except ValueError:
            return 0
    return 0


def _is_executable(section: dict[str, object]) -> bool:
    section = section.get("Section", section)
    flags = section.get("Flags", [])
    if isinstance(flags, dict):
        flags = flags.get("Flags", [])
    if isinstance(flags, list):
        return any(
            flag == "SHF_EXECINSTR"
            or isinstance(flag, dict) and flag.get("Name") == "SHF_EXECINSTR"
            for flag in flags
        )
    return False
