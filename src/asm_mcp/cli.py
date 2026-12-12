"""Command-line interface for ASM-MCP."""

from __future__ import annotations

import argparse
import json
import os
import pprint
import sys
from pathlib import Path
from typing import Any, Sequence

from asm_mcp import ReferenceDatabase, ReferenceError, build_database, validate_dataset
from asm_mcp.errors import ToolchainError


DEFAULT_DATABASE = Path(os.environ.get("ASM_MCP_DATABASE", "data/reference.sqlite3"))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="asm-mcp")
    parser.add_argument(
        "--database", type=Path, default=DEFAULT_DATABASE,
        help="reference database path (default: %(default)s)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="write JSON output (binary fields are represented as lowercase hex)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    data = commands.add_parser("data", help="manage reference datasets")
    data_commands = data.add_subparsers(dest="data_command", required=True)
    validate = data_commands.add_parser("validate", help="validate a local source dataset")
    validate.add_argument("source", choices=("intel", "uops"))
    validate.add_argument("path", type=Path)
    validate.add_argument("--sha256")
    build = data_commands.add_parser("build", help="build a reference database snapshot")
    build.add_argument("--intel", type=Path)
    build.add_argument("--uops", type=Path)
    build.add_argument("--intel-sha256")
    build.add_argument("--uops-sha256")
    data_commands.add_parser("status", help="show imported dataset metadata")

    intrinsic = commands.add_parser("intrinsic", help="query intrinsics")
    intrinsic_commands = intrinsic.add_subparsers(dest="intrinsic_command", required=True)
    get_intrinsic = intrinsic_commands.add_parser("get")
    get_intrinsic.add_argument("name")
    search_intrinsic = intrinsic_commands.add_parser("search")
    search_intrinsic.add_argument("query", nargs="?", default="")
    _pagination(search_intrinsic)
    search_intrinsic.add_argument("--isa-extension", action="append", default=[])
    search_intrinsic.add_argument("--input-type", action="append", default=[])
    search_intrinsic.add_argument("--return-type")
    search_intrinsic.add_argument("--vector-width", type=int)
    search_intrinsic.add_argument("--category")

    instruction = commands.add_parser("instruction", help="query instruction forms")
    instruction_commands = instruction.add_subparsers(
        dest="instruction_command", required=True
    )
    get_instruction = instruction_commands.add_parser("get")
    get_instruction.add_argument("identifier")
    _pagination(get_instruction)
    search_instruction = instruction_commands.add_parser("search")
    search_instruction.add_argument("query", nargs="?", default="")
    _pagination(search_instruction)
    search_instruction.add_argument("--architecture")
    search_instruction.add_argument("--mnemonic")
    search_instruction.add_argument("--isa-extension", action="append", default=[])
    search_instruction.add_argument("--operand-type", action="append", default=[])
    search_instruction.add_argument("--operand-width", type=int)
    search_instruction.add_argument("--vector-width", type=int)
    search_instruction.add_argument("--memory-operand", action=argparse.BooleanOptionalAction)
    search_instruction.add_argument("--microarchitecture")
    search_instruction.add_argument("--category")

    performance = commands.add_parser("performance", help="query measured performance")
    performance_commands = performance.add_subparsers(
        dest="performance_command", required=True
    )
    get_performance = performance_commands.add_parser("get")
    get_performance.add_argument("identifier")
    get_performance.add_argument("--cpu", required=True)
    _pagination(get_performance)

    commands.add_parser("microarchitectures", help="list known microarchitectures")
    _add_toolchain_commands(commands)
    serve = commands.add_parser("serve", help="serve ASM-MCP over MCP")
    serve.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    serve.add_argument("--host", help="HTTP listen address (default: 127.0.0.1)")
    serve.add_argument("--port", type=int, help="HTTP listen port (default: 8080)")
    return parser


def _add_toolchain_commands(commands: Any) -> None:
    toolchain = commands.add_parser("toolchain", help="compiler and assembly tools")
    toolchain_commands = toolchain.add_subparsers(dest="toolchain_command", required=True)
    toolchain_commands.add_parser("list", help="list installed tools and versions")
    targets = toolchain_commands.add_parser("targets", help="list installed LLVM target options")
    targets.add_argument("--architecture", default="x86_64")

    compile_parser = commands.add_parser("compile", help="compile a source file")
    _input_argument(compile_parser)
    compile_parser.add_argument("--compiler", choices=("gcc", "clang", "g++", "clang++"),
                                default="gcc")
    compile_parser.add_argument("--language", choices=("c", "c++"))
    compile_parser.add_argument("--compiler-version", type=int, help="installed compiler major")
    compile_parser.add_argument("--standard")
    compile_parser.add_argument("-O", "--optimization", default="O2")
    compile_parser.add_argument("--architecture", default="x86_64")
    compile_parser.add_argument("--cpu", default="x86-64")
    compile_parser.add_argument("--feature", action="append", default=[])
    compile_parser.add_argument("--syntax", choices=("intel", "att"), default="intel")
    compile_parser.add_argument("--output", type=Path, help="write object bytes to this path")
    compile_parser.add_argument(
        "--emit", choices=("assembly", "object", "disassembly", "both", "all"), default="both",
    )

    assemble_parser = commands.add_parser("assemble", help="assemble source into an ELF object")
    _input_argument(assemble_parser)
    _target_arguments(assemble_parser)
    assemble_parser.add_argument("--syntax", choices=("intel", "att"), default="intel")
    assemble_parser.add_argument("--output", type=Path, help="write object bytes to this path")

    disassemble_parser = commands.add_parser(
        "disassemble", help="decode raw bytes or an ELF object",
    )
    disassemble_parser.add_argument("path", type=Path, help="input path, or - for stdin")
    disassemble_parser.add_argument("--format", choices=("raw", "elf"), default="raw")
    disassemble_parser.add_argument("--offset", type=int, default=0)
    disassemble_parser.add_argument("--syntax", choices=("intel", "att"), default="intel")

    inspect_parser = commands.add_parser("inspect", help="inspect an x86-64 ELF object")
    inspect_parser.add_argument("path", type=Path, help="input path, or - for stdin")

    encode_parser = commands.add_parser("encode", help="encode a single instruction")
    _input_argument(encode_parser)
    encode_parser.add_argument("--cpu", default="x86-64")
    encode_parser.add_argument("--feature", action="append", default=[])
    encode_parser.add_argument("--syntax", choices=("intel", "att"), default="intel")
    encode_parser.add_argument("--output", type=Path, help="write machine bytes to this path")

    decode_parser = commands.add_parser("decode", help="decode a single raw instruction")
    decode_parser.add_argument("path", type=Path, help="input path, or - for stdin")
    decode_parser.add_argument("--offset", type=int, default=0)
    decode_parser.add_argument("--syntax", choices=("intel", "att"), default="intel")

    analyze_parser = commands.add_parser("analyze", help="run LLVM MCA static analysis")
    _input_argument(analyze_parser)
    analyze_parser.add_argument("--architecture", default="x86_64")
    analyze_parser.add_argument("--cpu", default="skylake")
    analyze_parser.add_argument("--syntax", choices=("intel", "att"), default="intel")
    analyze_parser.add_argument("--iterations", type=int, default=100)
    analyze_parser.add_argument(
        "--include", action="append", default=[],
        choices=("instruction_info", "resource_pressure", "timeline", "dispatch_stats",
                 "scheduler_stats", "bottlenecks"),
        help="add an optional view; instruction info and resource pressure are included by default",
    )

    census_parser = commands.add_parser("census", help="count and classify decoded instructions")
    _input_argument(census_parser)
    _target_arguments(census_parser)
    census_parser.add_argument("--syntax", choices=("intel", "att"), default="intel")
    census_parser.add_argument("--format", choices=("assembly", "raw", "elf"), default="assembly")
    census_parser.add_argument("--reference", action="store_true",
                               help="resolve forms using the configured reference database")

    compare_parser = commands.add_parser("compare", help="compare assembly or compiler outputs")
    compare_commands = compare_parser.add_subparsers(dest="compare_command", required=True)
    assembly = compare_commands.add_parser("assembly", help="compare two assembly files")
    assembly.add_argument("before", type=Path)
    assembly.add_argument("after", type=Path)
    assembly.add_argument("--syntax", choices=("intel", "att"), default="intel")
    _target_arguments(assembly)
    assembly.add_argument("--analyze-cpu")
    assembly.add_argument("--iterations", type=int, default=100)
    compilers = compare_commands.add_parser("compilers", help="compare compiler configurations")
    _input_argument(compilers)
    compilers.add_argument("--compiler", action="append", required=True,
                           choices=("gcc", "g++", "clang", "clang++"),
                           help="repeat for each configuration, at least twice")
    compilers.add_argument("--compiler-version", action="append", type=int, default=[])
    compilers.add_argument("--optimization", action="append", default=[])
    compilers.add_argument("--cpu", action="append", default=[])
    compilers.add_argument("--feature", action="append", default=[])
    compilers.add_argument("--standard")
    compilers.add_argument("--language", choices=("c", "c++"))
    compilers.add_argument("--analyze-cpu")
    compilers.add_argument("--iterations", type=int, default=100)


def _input_argument(parser: Any) -> None:
    parser.add_argument("path", type=Path, help="input path, or - for stdin")


def _target_arguments(parser: Any) -> None:
    parser.add_argument("--architecture", default="x86_64")
    parser.add_argument("--cpu", default="x86-64")
    parser.add_argument("--feature", action="append", default=[])


def _pagination(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--offset", type=int, default=0)


def _query(database: ReferenceDatabase, args: argparse.Namespace) -> Any:
    if args.command == "data":
        return database.dataset_info()

    if args.command == "intrinsic":
        if args.intrinsic_command == "get":
            return database.get_intrinsic(args.name)
        return database.search_intrinsics(
            args.query,
            isa_extensions=args.isa_extension,
            input_types=args.input_type,
            return_type=args.return_type,
            vector_width=args.vector_width,
            category=args.category,
            limit=args.limit,
            offset=args.offset,
        )

    if args.command == "instruction":
        if args.instruction_command == "get":
            return database.get_instruction(
                args.identifier, limit=args.limit, offset=args.offset
            )
        return database.search_instructions(
            args.query,
            architecture=args.architecture,
            mnemonic=args.mnemonic,
            isa_extensions=args.isa_extension,
            operand_types=args.operand_type,
            operand_width=args.operand_width,
            vector_width=args.vector_width,
            memory_operand=args.memory_operand,
            microarchitecture=args.microarchitecture,
            category=args.category,
            limit=args.limit,
            offset=args.offset,
        )

    if args.command == "performance":
        return database.get_performance(
            args.identifier, args.cpu, limit=args.limit, offset=args.offset
        )
    return database.list_microarchitectures()


def _read_bytes(path: Path, limit: int) -> bytes:
    if str(path) == "-":
        data = sys.stdin.buffer.read(limit + 1)
    else:
        with path.open("rb") as source:
            data = source.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"input exceeds {limit} bytes")
    return data


def _read_text(path: Path, limit: int = 256 * 1024) -> str:
    data = _read_bytes(path, limit)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("input must be UTF-8 text") from error


def _toolchain_query(args: argparse.Namespace) -> Any:
    from asm_mcp.analysis.comparison import compare_assembly, compare_compilers
    from asm_mcp.analysis.instruction_census import instruction_census
    from asm_mcp.analysis.llvm_mca import analyze_assembly
    from asm_mcp.toolchain.assembler import MAX_ASSEMBLY_BYTES, assemble, encode_instruction
    from asm_mcp.toolchain.compiler import MAX_SOURCE_BYTES, compile_source
    from asm_mcp.toolchain.discovery import list_tools
    from asm_mcp.toolchain.disassembler import (
        MAX_BINARY_SIZE, decode_instruction, disassemble_object, disassemble_raw,
    )
    from asm_mcp.toolchain.object_inspection import inspect_object
    from asm_mcp.toolchain.targets import list_targets

    if args.command == "toolchain":
        if args.toolchain_command == "list":
            return list_tools()
        return list_targets(args.architecture)
    if args.command == "compile":
        groups = {"both": ("assembly", "object"), "all": ("assembly", "object", "disassembly")}
        outputs = groups.get(args.emit, (args.emit,))
        language = args.language or ("c++" if args.compiler in {"g++", "clang++"} else "c")
        result = compile_source(
            _read_text(args.path, MAX_SOURCE_BYTES), compiler=args.compiler, language=language,
            version=args.compiler_version, standard=args.standard,
            optimization=_optimization(args.optimization),
            architecture=args.architecture, cpu=args.cpu, features=tuple(args.feature),
            syntax=args.syntax, outputs=outputs,
        )
        _write_binary_output(args.output, result, "object")
        return result
    if args.command == "assemble":
        result = assemble(
            _read_text(args.path, MAX_ASSEMBLY_BYTES), architecture=args.architecture,
            cpu=args.cpu, features=tuple(args.feature), syntax=args.syntax,
        )
        _write_binary_output(args.output, result, "object")
        return result
    if args.command == "encode":
        result = {"bytes": encode_instruction(
            _read_text(args.path, MAX_ASSEMBLY_BYTES), cpu=args.cpu, features=tuple(args.feature),
            syntax=args.syntax,
        )}
        _write_binary_output(args.output, result, "bytes")
        return result
    if args.command == "decode":
        return decode_instruction(
            _read_bytes(args.path, 15), syntax=args.syntax, offset=args.offset,
        )
    if args.command == "disassemble":
        data = _read_bytes(args.path, MAX_BINARY_SIZE)
        if args.format == "elf":
            if args.offset:
                raise ValueError("--offset applies to raw input")
            return disassemble_object(data, syntax=args.syntax)
        return disassemble_raw(data, syntax=args.syntax, offset=args.offset)
    if args.command == "inspect":
        return inspect_object(_read_bytes(args.path, MAX_BINARY_SIZE))
    if args.command == "analyze":
        views = tuple(dict.fromkeys(("instruction_info", "resource_pressure", *args.include)))
        return analyze_assembly(
            _read_text(args.path, MAX_ASSEMBLY_BYTES), architecture=args.architecture,
            cpu=args.cpu, syntax=args.syntax, iterations=args.iterations, include=views,
        )
    if args.command == "census":
        if args.format == "assembly":
            source = _read_text(args.path, MAX_ASSEMBLY_BYTES)
        else:
            data = _read_bytes(args.path, MAX_BINARY_SIZE)
            decode = disassemble_object if args.format == "elf" else disassemble_raw
            source = decode(data, syntax=args.syntax)["instructions"]
        options = {"architecture": args.architecture, "cpu": args.cpu,
                   "features": tuple(args.feature), "syntax": args.syntax}
        if args.reference:
            with ReferenceDatabase(args.database) as database:
                return instruction_census(source, reference=database, **options)
        return instruction_census(source, **options)
    if args.command == "compare":
        if args.compare_command == "assembly":
            return compare_assembly(
                _read_text(args.before, MAX_ASSEMBLY_BYTES),
                _read_text(args.after, MAX_ASSEMBLY_BYTES),
                architecture=args.architecture, syntax=args.syntax, cpu=args.cpu,
                features=tuple(args.feature), analyze_cpu=args.analyze_cpu,
                iterations=args.iterations,
            )
        configs = _compiler_configurations(args)
        return compare_compilers(
            _read_text(args.path, MAX_SOURCE_BYTES), configs, analyze_cpu=args.analyze_cpu,
            iterations=args.iterations,
        )
    raise ValueError(f"unsupported command {args.command}")


def _compiler_configurations(args: argparse.Namespace) -> list[dict[str, Any]]:
    count = len(args.compiler)

    def per_compiler(items: list[Any], default: Any, flag: str) -> list[Any]:
        if not items:
            return [default] * count
        if len(items) == 1:
            return items * count
        if len(items) != count:
            raise ValueError(f"provide one {flag} for all compilers or one per compiler")
        return items

    optimizations = [_optimization(value) for value in
                     per_compiler(args.optimization, "O2", "--optimization")]
    versions = per_compiler(args.compiler_version, None, "--compiler-version")
    cpus = per_compiler(args.cpu, "x86-64", "--cpu")
    return [
        {"name": f"{compiler}-{version or 'default'}-{optimization}-{cpu}",
         "compiler": compiler, "version": version, "optimization": optimization, "cpu": cpu,
         "language": args.language or ("c++" if compiler in {"g++", "clang++"} else "c"),
         "features": tuple(args.feature), "standard": args.standard}
        for compiler, version, optimization, cpu in zip(
            args.compiler, versions, optimizations, cpus, strict=True,
        )
    ]


def _optimization(value: str) -> str:
    return value if value.startswith("O") else f"O{value}"


def _write_binary_output(path: Path | None, result: dict[str, Any], key: str) -> None:
    binary = result.get(key)
    if path is not None:
        if not isinstance(binary, bytes):
            raise ValueError(f"requested output does not contain {key} bytes")
        path.write_bytes(binary)


def _json_safe(value: Any) -> Any:
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


def _write_result(result: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(_json_safe(result), indent=2, sort_keys=True, default=str))
    else:
        pprint.pprint(result, sort_dicts=False, width=100)


def main(argv: Sequence[str] | None = None) -> int:
    """
    Run the command-line interface.

    :param argv: Optional argument sequence, primarily for embedding and tests.
    :returns: Process exit status.
    """
    parser = _parser()
    args = parser.parse_args(argv)
    if hasattr(args, "limit") and args.limit < 1:
        parser.error("--limit must be greater than zero")
    if hasattr(args, "offset") and args.offset < 0:
        parser.error("--offset cannot be negative")

    try:
        if args.command == "serve":
            try:
                from asm_mcp.mcp.server import run_server
            except ModuleNotFoundError as error:
                if error.name == "mcp":
                    raise RuntimeError("install the 'asm-mcp[mcp]' extra to use serve") from None
                raise
            run_server(args.transport, database=args.database, host=args.host, port=args.port)
            return 0
        if args.command == "data" and args.data_command == "validate":
            result = validate_dataset(args.source, args.path, sha256=args.sha256)
        elif args.command == "data" and args.data_command == "build":
            result = build_database(
                args.database,
                intel=args.intel,
                uops=args.uops,
                intel_sha256=args.intel_sha256,
                uops_sha256=args.uops_sha256,
            )
        elif args.command in {"compile", "assemble", "encode", "decode", "disassemble",
                             "inspect", "analyze", "census", "compare", "toolchain"}:
            result = _toolchain_query(args)
        else:
            with ReferenceDatabase(args.database) as database:
                result = _query(database, args)
        if not args.json and isinstance(result, dict):
            result = {key: (f"<binary: {len(value)} bytes>" if isinstance(value, bytes) else value)
                      for key, value in result.items()}
        _write_result(result, args.json)
    except (ReferenceError, ToolchainError, OSError, ValueError, RuntimeError) as error:
        print(f"asm-mcp: {error}", file=sys.stderr)
        return 1
    return 0
