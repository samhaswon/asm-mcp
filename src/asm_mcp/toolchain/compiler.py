"""Compile bounded, self-contained C and C++ source with installed toolchains."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from asm_mcp.toolchain.subprocesses import ToolRunner

MAX_SOURCE_BYTES = 256 * 1024
_COMPILERS = {"gcc": "c", "clang": "c", "g++": "c++", "clang++": "c++"}
_OPTIMIZATIONS = {"O0", "O1", "O2", "O3", "Os", "Oz", "Og", "Ofast"}
_ARCHITECTURES = {"x86_64": "x86_64-linux-gnu"}
_FEATURES = {
    "sse", "sse2", "sse3", "ssse3", "sse4.1", "sse4.2", "avx", "avx2",
    "avx512f", "avx512bw", "avx512cd", "avx512dq", "avx512vl", "avx512vbmi",
    "avx512vbmi2", "avx512vnni", "avx512bitalg", "avx512vpopcntdq", "avx512bf16",
    "avx512fp16", "avx_vnni", "avx_vnni_int8", "avx_vnni_int16", "fma", "bmi",
    "bmi2", "popcnt", "aes", "pclmul", "sha", "gfni", "vaes", "vpclmulqdq",
    "amx_tile", "amx_int8", "amx_bf16",
}
_FEATURE_FLAGS = {
    "avx_vnni": "avxvnni",
    "avx_vnni_int8": "avxvnniint8",
    "avx_vnni_int16": "avxvnniint16",
    "amx_tile": "amx-tile",
    "amx_int8": "amx-int8",
    "amx_bf16": "amx-bf16",
}
_CPU_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_ASM_RE = re.compile(r"\b(?:asm|__asm|__asm__)\b", re.IGNORECASE)
_DIRECTIVE_RE = re.compile(r"^\s*#\s*([A-Za-z_][A-Za-z_0-9]*)\b(.*)$")
_INCLUDE_RE = re.compile(r"<([A-Za-z0-9_./+-]+)>\s*")
_DIRECTIVES = {"include", "define", "undef", "if", "ifdef", "ifndef", "elif", "else", "endif"}
_UNSAFE_IDENTIFIERS = {"_Pragma", "__pragma", "__has_include", "__has_embed"}
_PP_NUMBER = re.compile(r"[0-9](?:[eEpP][+-]|'[0-9A-Za-z_]|[0-9A-Za-z_.])*")


def _validate_source(source: str) -> str:
    """
    Validate the source and return the normalized text passed to the compiler.

    :param source: C or C++ source text.
    """
    if not isinstance(source, str):
        raise ValueError("source must be text")
    try:
        encoded = source.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("source must be valid UTF-8") from exc
    if len(encoded) > MAX_SOURCE_BYTES:
        raise ValueError(f"source exceeds {MAX_SOURCE_BYTES} bytes")
    source = source.replace("\r\n", "\n").replace("\r", "\n")
    if re.search(r"\\[ \t\f\v]*\n", source):
        raise ValueError("line splicing is not supported")
    if "\x00" in source:
        raise ValueError("source must not contain null bytes")
    if re.search(r"(?:u8|u|U|L)?R\"", source):
        raise ValueError("C++ raw string literals are not supported")
    if re.search(r"\\u[0-9A-Fa-f]{4}|\\U[0-9A-Fa-f]{8}", source):
        raise ValueError("universal character names are not supported")
    if re.search(r"\?\?[=/'()!<>-]", source) or "%:" in source:
        raise ValueError("trigraph and preprocessor digraph tokens are not supported")
    sanitized = _sanitize_c_tokens(source)
    if "##" in sanitized:
        raise ValueError("preprocessor token pasting is not supported")
    if _ASM_RE.search(sanitized):
        raise ValueError("inline assembly is not supported")
    if re.search(r"\b(?:" + "|".join(_UNSAFE_IDENTIFIERS) + r")\b", sanitized):
        raise ValueError("unsupported preprocessor operator")
    for line in sanitized.splitlines():
        directive = _DIRECTIVE_RE.fullmatch(line)
        if not directive:
            continue
        name, argument = directive.groups()
        if name not in _DIRECTIVES:
            raise ValueError(f"unsupported preprocessor directive: {name}")
        if name == "include":
            match = _INCLUDE_RE.fullmatch(argument.strip())
            if not match or not all(
                re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*", part)
                for part in match.group(1).split("/")
            ):
                raise ValueError("only relative angle-bracket system includes are supported")
    return source


def _sanitize_c_tokens(source: str) -> str:
    """
    Replace comments with whitespace and literals with a non-whitespace marker.
    """
    result: list[str] = []
    index = 0
    while index < len(source):
        if source.startswith("//", index):
            end = source.find("\n", index)
            if end < 0:
                result.append(" " * (len(source) - index))
                break
            result.append(" " * (end - index))
            index = end
        elif source.startswith("/*", index):
            end = source.find("*/", index + 2)
            if end < 0:
                raise ValueError("unterminated block comment")
            result.append(" ")
            index = end + 2
        elif (source[index] in "0123456789"
              and (index == 0 or not (source[index - 1].isalnum() or source[index - 1] == "_"))
              and (number := _PP_NUMBER.match(source, index))):
            result.append(number.group())
            index = number.end()
        elif source[index] in {"'", '"'}:
            quote = source[index]
            end = index + 1
            while end < len(source):
                if source[end] == "\\":
                    end += 2
                elif source[end] == quote:
                    end += 1
                    break
                elif source[end] == "\n":
                    raise ValueError("newline in string or character literal")
                else:
                    end += 1
            else:
                raise ValueError("unterminated string or character literal")
            result.append("@")
            index = end
        else:
            result.append(source[index])
            index += 1
    return "".join(result)


def _validate_options(
    compiler: str,
    language: str,
    standard: str | None,
    optimization: str,
    architecture: str,
    cpu: str,
    features: tuple[str, ...],
    syntax: str,
    outputs: tuple[str, ...],
) -> tuple[str, ...]:
    if compiler not in _COMPILERS:
        raise ValueError("compiler must be gcc, clang, g++, or clang++")
    if _COMPILERS[compiler] != language:
        raise ValueError("compiler and language do not match")
    standard_pattern = (
        r"(?:gnu|c)(?:89|90|99|11|17|18|23|2x)" if language == "c"
        else r"(?:gnu|c)\+\+(?:98|03|11|14|17|20|23|26|2a|2b|2c)"
    )
    if standard is not None and not re.fullmatch(standard_pattern, standard):
        raise ValueError("unsupported language standard")
    if optimization not in _OPTIMIZATIONS:
        raise ValueError("unsupported optimization level")
    if architecture not in _ARCHITECTURES:
        raise ValueError("unsupported target architecture")
    if not _CPU_RE.fullmatch(cpu) or cpu.lower() == "native":
        raise ValueError("invalid CPU name")
    if syntax not in {"intel", "att"}:
        raise ValueError("syntax must be intel or att")
    if not outputs or set(outputs) - {"assembly", "object", "disassembly"}:
        raise ValueError("outputs must contain assembly, object, and/or disassembly")
    if len(set(outputs)) != len(outputs):
        raise ValueError("outputs must not contain duplicates")
    flags = []
    for feature in features:
        name = feature[1:] if feature.startswith(("+", "-")) else feature
        if name not in _FEATURES:
            raise ValueError("unsupported ISA feature name")
        normalized = _FEATURE_FLAGS.get(name, name)
        flags.append(f"-mno-{normalized}" if feature.startswith("-") else f"-m{normalized}")
    return tuple(flags)


def compile_source(
    source: str,
    *,
    compiler: str = "gcc",
    version: int | None = None,
    language: str | None = None,
    standard: str | None = None,
    optimization: str = "O2",
    architecture: str = "x86_64",
    cpu: str = "x86-64",
    features: tuple[str, ...] = (),
    syntax: str = "intel",
    outputs: tuple[str, ...] = ("assembly", "object"),
    runner: "ToolRunner | None" = None,
) -> dict[str, Any]:
    """
    Compile source to requested textual assembly and/or object bytes.

    :param source: Self-contained C or C++ source text.
    :param compiler: Installed compiler key.
    :param version: Optional exact compiler major version.
    :param language: Either ``c`` or ``c++``. Inferred from the compiler if omitted.
    :param standard: Explicit C or C++ language standard.
    :param optimization: Supported optimization level without the leading dash.
    :param architecture: Supported target architecture.
    :param cpu: Compiler CPU model name.
    :param features: ISA feature names to enable.
    :param syntax: Assembly syntax for textual output.
    :param outputs: Requested output types.
    :param runner: Optional restricted subprocess runner.
    :returns: Result fields for requested outputs, tool metadata, and diagnostics.
    """
    source = _validate_source(source)
    string_options = (compiler, optimization, architecture, cpu, syntax)
    if not all(isinstance(value, str) for value in string_options):
        raise ValueError("compiler options must use strings")
    if compiler not in _COMPILERS:
        raise ValueError("compiler must be gcc, clang, g++, or clang++")
    if language is None:
        language = _COMPILERS[compiler]
    elif not isinstance(language, str):
        raise ValueError("language must use a string")
    if standard is not None and not isinstance(standard, str):
        raise ValueError("standard must be a string or None")
    if isinstance(features, str) or isinstance(outputs, str):
        raise ValueError("features and outputs must be sequences of strings")
    try:
        feature_values = tuple(features)
        output_values = tuple(outputs)
    except TypeError as exc:
        raise ValueError("features and outputs must be sequences of strings") from exc
    if not all(isinstance(value, str) for value in (*feature_values, *output_values)):
        raise ValueError("features and outputs must be sequences of strings")
    feature_flags = _validate_options(
        compiler, language, standard, optimization, architecture, cpu,
        feature_values, syntax, output_values,
    )
    if version is not None and (type(version) is not int or not 1 <= version <= 99):
        raise ValueError("compiler version must be a major version from 1 to 99")
    tool_name = f"{compiler}-{version}" if version is not None else compiler
    if runner is None:
        from asm_mcp.toolchain.subprocesses import ToolRunner

        runner = ToolRunner()
    source_data = source.encode("utf-8")
    if len(source_data) > runner.limits.input_bytes:
        raise ValueError(f"source exceeds {runner.limits.input_bytes} bytes")
    result: dict[str, Any] = {"diagnostics": ""}
    diagnostics = []
    object_requested = "object" in output_values
    object_needed = object_requested or "disassembly" in output_values
    with runner.workspace() as directory:
        (directory / "input.c").write_bytes(source_data)
        target_flags = (["-m64", f"-march={cpu}"] if compiler in {"gcc", "g++"}
                        else ["-target", _ARCHITECTURES[architecture], f"-march={cpu}"])
        common = ["-x", language, *([f"-std={standard}"] if standard else []),
                  f"-O{optimization[1:]}", *target_flags, *feature_flags]
        if "assembly" in output_values:
            args = [*common, "-S", f"-masm={syntax}", "input.c", "-o", "output.s"]
            assembled = runner.run(
                tool_name, args, directory=directory, outputs=("output.s",),
            )
            result["assembly"] = (directory / "output.s").read_text(encoding="utf-8")
            diagnostics.append(assembled.stderr.decode("utf-8", errors="replace"))
        if object_needed:
            args = [*common, "-c", "input.c", "-o", "output.o"]
            compiled = runner.run(
                tool_name, args, directory=directory, outputs=("output.o",),
            )
            object_code = (directory / "output.o").read_bytes()
            if object_requested:
                result["object"] = object_code
            diagnostics.append(compiled.stderr.decode("utf-8", errors="replace"))
            if "disassembly" in output_values:
                from asm_mcp.toolchain.disassembler import disassemble_object

                result["disassembly"] = disassemble_object(
                    object_code, syntax=syntax, runner=runner,
                )
        completed = assembled if "assembly" in output_values else compiled
        result["diagnostics"] = "".join(dict.fromkeys(diagnostics))
        result["tool"] = completed.tool.name
        result["version"] = completed.tool.version
    return result
