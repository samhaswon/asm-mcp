"""Disassemble bounded x86-64 machine code with LLVM objdump."""

from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import TYPE_CHECKING

from asm_mcp.errors import ToolchainError

if TYPE_CHECKING:
    from asm_mcp.toolchain.subprocesses import ToolRunner

MAX_BINARY_SIZE = 4 * 1024 * 1024
_INSTRUCTION = re.compile(r"^\s*([0-9a-fA-F]+):\s*((?:[0-9a-fA-F]{2}\s+)+)\s*(.*)$")
_SECTION = re.compile(r"^Disassembly of section (.+):$")
_SYMBOL = re.compile(r"^([0-9a-fA-F]+) <(.*)>:$")
_RELOCATION = re.compile(r"^\s*([0-9a-fA-F]+):\s+(R_\S+)\s+(.*)$")
_MAX_ADDRESS = (1 << 64) - 1


def disassemble_raw(
    data: bytes, syntax: str = "intel", offset: int = 0,
    runner: ToolRunner | None = None,
) -> dict[str, object]:
    """
    Disassemble raw x86-64 bytes.

    :param data: Machine code bytes, limited to four MiB.
    :param syntax: Either ``intel`` or ``att``.
    :returns: Structured decoded instructions and their offsets.
    :raises ValueError: If input or syntax is invalid.
    :raises ToolchainError: If LLVM objdump is unavailable or fails.
    """
    if not isinstance(data, bytes) or len(data) > MAX_BINARY_SIZE:
        raise ValueError("data must be bytes no larger than 4 MiB")
    if syntax not in {"intel", "att"}:
        raise ValueError("syntax must be 'intel' or 'att'")
    if type(offset) is not int or not 0 <= offset <= _MAX_ADDRESS - max(0, len(data) - 1):
        raise ValueError("offset and byte range must fit in a 64-bit address")
    if not data:
        return {"architecture": "x86_64", "instructions": [], "diagnostics": []}
    runner = _get_runner(runner)
    with runner.workspace() as directory:
        Path(directory, "input.o").write_bytes(_raw_elf(data))
        arguments = ["-d", "--disassemble-zeroes", f"--adjust-vma={offset}"]
        arguments.append("--x86-asm-syntax=intel" if syntax == "intel" else "--x86-asm-syntax=att")
        result = runner.run("llvm-objdump", arguments + ["input.o"], directory=directory)
    output = result.stdout.decode("utf-8", errors="replace")
    instructions = _parse_instructions(output)
    decoded_bytes = sum(len(bytes.fromhex(str(item["bytes"]))) for item in instructions)
    undecoded = [item for item in instructions if item["mnemonic"] == "<unknown>"]
    diagnostics = result.stderr.decode("utf-8", errors="replace").splitlines()
    if decoded_bytes != len(data):
        diagnostics.append("LLVM objdump did not report the complete byte sequence")
    if undecoded:
        diagnostics.append(f"LLVM objdump could not decode {len(undecoded)} byte span(s)")
    return {
        "architecture": "x86_64",
        "instructions": instructions,
        "diagnostics": diagnostics,
    }


def disassemble_object(
    data: bytes, syntax: str = "intel", runner: ToolRunner | None = None
) -> dict[str, object]:
    """
    Disassemble executable sections of an x86-64 ELF object.

    :param data: ELF object bytes, limited to four MiB.
    :param syntax: Either ``intel`` or ``att``.
    :returns: Structured decoded instructions and their object offsets.
    :raises ValueError: If input or syntax is invalid.
    :raises ToolchainError: If LLVM objdump is unavailable or fails.
    """
    if not isinstance(data, bytes) or len(data) > MAX_BINARY_SIZE:
        raise ValueError("data must be bytes no larger than 4 MiB")
    if len(data) < 64 or data[:4] != b"\x7fELF" or data[4:6] != b"\x02\x01":
        raise ValueError("input must be a 64-bit little-endian ELF object")
    if int.from_bytes(data[18:20], "little") != 62:
        raise ValueError("only x86-64 ELF objects are supported")
    if syntax not in {"intel", "att"}:
        raise ValueError("syntax must be 'intel' or 'att'")
    runner = _get_runner(runner)
    with runner.workspace() as directory:
        Path(directory, "input.o").write_bytes(data)
        arguments = ["-dr", "--disassemble-zeroes"]
        arguments.append("--x86-asm-syntax=intel" if syntax == "intel" else "--x86-asm-syntax=att")
        result = runner.run("llvm-objdump", arguments + ["input.o"], directory=directory)
        output = result.stdout.decode("utf-8", errors="replace")
    instructions, symbols, relocations = _parse_objdump(output)
    return {
        "architecture": "x86_64",
        "instructions": instructions,
        "symbols": symbols,
        "relocations": relocations,
        "diagnostics": result.stderr.decode("utf-8", errors="replace").splitlines(),
        "disassembly": output.strip(),
    }


def decode_instruction(
    data: bytes, *, syntax: str = "intel", offset: int = 0, runner: ToolRunner | None = None,
) -> dict[str, object]:
    """
    Decode an entire x86-64 byte string as one instruction.

    :param data: Instruction bytes, up to the architectural maximum of 15 bytes.
    :param syntax: Intel or AT&T assembly syntax.
    :param offset: Base address used for the decoded instruction.
    :param runner: Optional shared subprocess runner.
    :return: Decoded mnemonic, operands, address, and original bytes.
    """
    if not isinstance(data, bytes) or not 1 <= len(data) <= 15:
        raise ValueError("one x86-64 instruction must contain 1 to 15 bytes")
    result = disassemble_raw(data, syntax=syntax, offset=offset, runner=runner)
    instructions = result["instructions"]
    if len(instructions) != 1 or instructions[0]["mnemonic"] == "<unknown>":
        raise ValueError("input must decode as exactly one instruction")
    if len(instructions[0]["bytes"]) != 2 * len(data):
        raise ValueError("input contains bytes outside the decoded instruction")
    return instructions[0]


def parse_disassembly(output: str) -> list[dict[str, object]]:
    """
    Parse LLVM objdump instruction rows.

    :param output: Text emitted by LLVM objdump.
    :returns: Instruction records with byte offsets, bytes and decoded text.
    """
    return _parse_instructions(output)


def _parse_instructions(output: str) -> list[dict[str, object]]:
    return _parse_objdump(output)[0]


def _parse_objdump(output: str) -> tuple[list[dict[str, object]], list[dict[str, object]],
                                       list[dict[str, object]]]:
    instructions: list[dict[str, object]] = []
    symbols: list[dict[str, object]] = []
    relocations: list[dict[str, object]] = []
    section: str | None = None
    symbol: str | None = None
    for line in output.splitlines():
        if match := _SECTION.fullmatch(line):
            section, symbol = match.group(1), None
        elif match := _SYMBOL.fullmatch(line):
            symbol = match.group(2)
            symbols.append({"offset": int(match.group(1), 16), "name": symbol, "section": section})
        elif match := _RELOCATION.fullmatch(line):
            relocations.append({"offset": int(match.group(1), 16), "type": match.group(2),
                                "target": match.group(3), "section": section})
        elif match := _INSTRUCTION.fullmatch(line):
            decoded = match.group(3).strip()
            parts = decoded.split(None, 1)
            instructions.append({
                "offset": int(match.group(1), 16),
                "bytes": bytes.fromhex(match.group(2)).hex(),
                "mnemonic": parts[0] if parts else "<unknown>",
                "operands": parts[1].strip() if len(parts) > 1 else "",
                "text": decoded,
                "section": section,
                "symbol": symbol,
            })
    return instructions, symbols, relocations


def _raw_elf(data: bytes) -> bytes:
    names = b"\0.text\0.shstrtab\0"
    text_offset = 64
    names_offset = text_offset + len(data)
    section_offset = (names_offset + len(names) + 7) & ~7
    header = struct.pack(
        "<16sHHIQQQIHHHHHH",
        b"\x7fELF\x02\x01\x01" + b"\0" * 9,
        1, 62, 1, 0, 0, section_offset, 0, 64, 0, 0, 64, 3, 2,
    )
    null_section = b"\0" * 64
    text_section = struct.pack(
        "<IIQQQQIIQQ", 1, 1, 0x6, 0, text_offset, len(data), 0, 0, 1, 0
    )
    names_section = struct.pack(
        "<IIQQQQIIQQ", 7, 3, 0, 0, names_offset, len(names), 0, 0, 1, 0
    )
    padding = b"\0" * (section_offset - (names_offset + len(names)))
    return header + data + names + padding + null_section + text_section + names_section


def _get_runner(runner: ToolRunner | None) -> ToolRunner:
    if runner is not None:
        return runner
    from asm_mcp.toolchain.subprocesses import ToolRunner

    return ToolRunner()
