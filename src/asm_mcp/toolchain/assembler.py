"""Validate and assemble restricted x86 assembly input."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from asm_mcp.errors import ToolchainError

if TYPE_CHECKING:
    from asm_mcp.toolchain.subprocesses import ToolRunner

MAX_ASSEMBLY_BYTES = 64 * 1024
_ALLOWED_DIRECTIVES = {
    ".addrsig", ".addrsig_sym", ".align", ".ascii", ".asciz", ".att_syntax", ".balign", ".bss",
    ".byte", ".cfi_adjust_cfa_offset", ".cfi_def_cfa", ".cfi_def_cfa_offset",
    ".cfi_def_cfa_register", ".cfi_endproc", ".cfi_escape", ".cfi_lsda", ".cfi_offset",
    ".cfi_personality", ".cfi_register", ".cfi_rel_offset", ".cfi_remember_state",
    ".cfi_restore", ".cfi_restore_state", ".cfi_return_column", ".cfi_same_value",
    ".cfi_sections", ".cfi_signal_frame", ".cfi_startproc", ".cfi_undefined", ".data",
    ".file", ".globl", ".global", ".hidden", ".ident", ".intel_syntax", ".local", ".loc",
    ".long", ".p2align", ".quad", ".section", ".short", ".size", ".string", ".text",
    ".type", ".weak", ".word", ".zero",
}
_LABEL_RE = re.compile(r"^(?:[A-Za-z_.$][A-Za-z0-9_.$]*|[0-9]+):$")
_DIRECTIVE_RE = re.compile(r"^(\.[A-Za-z_][A-Za-z0-9_.]*)\b")
_SAFE_SECTION_RE = re.compile(
    r'^\.section\s+(?P<quote>"?)\.'
    r'(?:(?:text|data|rodata|bss)(?:\.[\w.]+)?|note\.(?:GNU-stack|gnu\.property))(?P=quote)'
    r'(?:\s*,\s*"(?P<flags>[a-zA-Z]*)"(?:\s*,\s*[@%](?:progbits|nobits)'
    r'(?:\s*,\s*[0-9]+)?)?)?$'
)


def validate_assembly(source: str, *, syntax: str = "intel") -> str:
    """
    Validate assembly input and return it unchanged.

    :param source: Untrusted assembly source.
    :raises ValueError: If the source is oversized or uses unsupported syntax.
    """
    if syntax not in {"intel", "att"}:
        raise ValueError("syntax must be 'intel' or 'att'")
    if not isinstance(source, str):
        raise ValueError("assembly source must be text")
    if len(source.encode("utf-8")) > MAX_ASSEMBLY_BYTES:
        raise ValueError(f"assembly source exceeds {MAX_ASSEMBLY_BYTES} bytes")
    for line_number, line in enumerate(source.splitlines(), 1):
        for statement in _statements(line):
            statement = statement.strip()
            while statement:
                label, separator, remainder = statement.partition(":")
                if separator and _LABEL_RE.fullmatch(f"{label.rstrip()}:"):
                    statement = remainder.strip()
                    continue
                break
            if not statement:
                continue
            directive = _DIRECTIVE_RE.match(statement)
            if directive:
                name = directive.group(1).lower()
                if name not in _ALLOWED_DIRECTIVES:
                    raise ValueError(f"unsupported assembler directive on line {line_number}")
                if name == ".section":
                    section = _SAFE_SECTION_RE.fullmatch(statement)
                    writable = section and "w" in (section.group("flags") or "")
                    if section is None or (writable and re.search(r'\s+"?\.text[.",\s]',
                                                                  statement)):
                        raise ValueError(f"unsupported section directive on line {line_number}")
            elif statement.startswith("."):
                raise ValueError(f"unsupported assembler directive on line {line_number}")
    return source


def _statements(line: str) -> list[str]:
    """
    Split one assembly line at comments and unquoted statement separators.
    """
    statements: list[str] = []
    current: list[str] = []
    quote: str | None = None
    escaped = False
    index = 0
    while index < len(line):
        char = line[index]
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\" and quote:
            current.append(char)
            escaped = True
        elif quote:
            current.append(char)
            if char == quote:
                quote = None
        elif char in {"'", '"'}:
            quote = char
            current.append(char)
        elif char == "#" or line[index:index + 2] == "//":
            break
        elif line[index:index + 2] == "/*":
            raise ValueError("block comments are not supported in assembly")
        elif char == ";":
            statements.append("".join(current))
            current = []
        else:
            current.append(char)
        index += 1
    if quote:
        raise ValueError("unterminated assembly literal")
    statements.append("".join(current))
    return statements


def assemble(
    source: str,
    *,
    architecture: str = "x86_64",
    cpu: str = "x86-64",
    features: tuple[str, ...] = (),
    syntax: str = "intel",
    runner: ToolRunner | None = None,
) -> dict[str, Any]:
    """
    Assemble validated source with LLVM MC.

    :param source: Assembly source text.
    :param architecture: LLVM target architecture.
    :param cpu: LLVM target CPU name.
    :param features: Explicit LLVM target feature names.
    :param syntax: Either ``intel`` or ``att``.
    :param runner: Optional shared tool runner.
    :raises ValueError: If an argument or source is invalid.
    :raises ToolchainError: If LLVM MC is unavailable or rejects the source.
    """
    if syntax not in {"intel", "att"}:
        raise ValueError("syntax must be 'intel' or 'att'")
    if architecture != "x86_64":
        raise ValueError("only x86_64 is supported")
    if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,64}", cpu) or cpu.lower() in {"native", "help"}:
        raise ValueError("invalid CPU")
    if any(not re.fullmatch(r"[+-]?[A-Za-z0-9_.-]+", feature) for feature in features):
        raise ValueError("invalid target feature")
    validated = validate_assembly(source, syntax=syntax)

    if runner is None:
        from asm_mcp.toolchain.subprocesses import ToolRunner

        runner = ToolRunner()
    target = "x86_64-pc-linux-gnu"
    arguments = [f"-triple={target}", f"-mcpu={cpu}"]
    if features:
        attributes = (feature if feature.startswith(("+", "-")) else f"+{feature}"
                      for feature in features)
        arguments.append(f"-mattr={','.join(attributes)}")
    arguments.extend(["-filetype=obj", "-o", "output.o"])
    if syntax == "intel":
        arguments.append("-x86-asm-syntax=intel")
    try:
        with runner.workspace() as directory:
            Path(directory, "input.s").write_text(validated, encoding="utf-8")
            result = runner.run(
                "llvm-mc",
                arguments + ["input.s"],
                directory=directory,
                outputs=("output.o",),
            )
            object_code = Path(directory, "output.o").read_bytes()
    except (OSError, ToolchainError) as error:
        raise ToolchainError(str(error)) from error
    diagnostics = result.stderr.decode("utf-8", errors="replace")
    if re.search(
        r"not a recognized (?:processor|feature)|ignoring (?:processor|feature)|"
        r"(?:unknown|unrecognized|invalid)\s+(?:CPU|processor|feature)",
        diagnostics,
        re.IGNORECASE,
    ):
        raise ValueError(diagnostics.strip())
    from asm_mcp.toolchain.disassembler import disassemble_object

    decoded = disassemble_object(object_code, syntax=syntax, runner=runner)
    return {
        "object": object_code,
        "diagnostics": diagnostics,
        "triple": target,
        "tool": result.tool.name,
        "version": result.tool.version,
        "instructions": decoded["instructions"],
        "relocations": decoded["relocations"],
    }


def encode_instruction(
    instruction: str,
    *,
    cpu: str = "x86-64",
    features: tuple[str, ...] = (),
    syntax: str = "intel",
    runner: ToolRunner | None = None,
) -> bytes:
    """
    Return machine-code bytes for exactly one instruction.

    :param instruction: One assembly instruction without labels or directives.
    :param cpu: LLVM target CPU name.
    :param features: Explicit LLVM target feature names.
    :param syntax: Either ``intel`` or ``att``.
    :param runner: Optional shared tool runner.
    :raises ValueError: If the input is not exactly one instruction.
    """
    if not isinstance(instruction, str):
        raise ValueError("instruction must be assembly text")
    statements = [
        item.strip() for line in instruction.splitlines() for item in _statements(line)
        if item.strip()
    ]
    if len(statements) != 1 or not re.match(r"^[a-zA-Z][a-zA-Z0-9]*\b", statements[0]):
        raise ValueError("input must contain one instruction without labels or directives")
    label, separator, _ = statements[0].partition(":")
    if separator and _LABEL_RE.fullmatch(f"{label.rstrip()}:"):
        raise ValueError("input must contain one instruction without labels or directives")
    result = assemble(
        instruction,
        cpu=cpu,
        features=features,
        syntax=syntax,
        runner=runner,
    )
    decoded = result["instructions"]
    if (len(decoded) != 1 or result["relocations"]
            or decoded[0]["mnemonic"] == "<unknown>"):
        raise ValueError("input must encode exactly one instruction")
    return bytes.fromhex(decoded[0]["bytes"])
