"""Static comparisons between hand-written assembly and compiler output."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
import re
from typing import Any

from .instruction_census import instruction_census


def _selection(census: dict[str, Any]) -> Counter[tuple[str, str]]:
    return Counter(
        (item["mnemonic"], " ".join(item["operands"].lower().split()))
        for item in census["instructions"]
    )


def compare_assembly(
    before: Iterable[Any] | str,
    after: Iterable[Any] | str,
    *,
    syntax: str = "intel",
    architecture: str = "x86_64",
    cpu: str = "x86-64",
    features: Iterable[str] = (),
    analyze_cpu: str | None = None,
    iterations: int = 100,
    runner: Any = None,
    mca_runner: Callable[[Any], Any] | None = None,
) -> dict[str, Any]:
    """
    Compare instruction and byte counts, selection, and optional MCA results.

    :param before: Original assembly or structured disassembly records.
    :param after: Revised assembly or structured disassembly records.
    :param syntax: Assembly syntax used for text input.
    :param architecture: Target architecture.
    :param cpu: Target CPU name.
    :param features: Explicit target features.
    :param analyze_cpu: Optional CPU model for static MCA analysis.
    :param iterations: Requested simulation iterations per MCA region.
    :param runner: Optional shared tool runner.
    :param mca_runner: Optional callable accepting either input and returning MCA data.
    :return: A JSON-compatible comparison report.
    """
    options = {"syntax": syntax, "architecture": architecture, "cpu": cpu,
               "features": features, "runner": runner}
    left = instruction_census(before, **options)
    right = instruction_census(after, **options)
    left_selection = _selection(left)
    right_selection = _selection(right)
    keys = left_selection.keys() | right_selection.keys()
    differences = [
        {"instruction": mnemonic, "operands": operands,
         "before_count": left_selection[(mnemonic, operands)],
         "after_count": right_selection[(mnemonic, operands)]}
        for mnemonic, operands in sorted(keys)
        if left_selection[(mnemonic, operands)] != right_selection[(mnemonic, operands)]
    ]
    report: dict[str, Any] = {
        "before": left,
        "after": right,
        "instruction_count_delta": right["instruction_count"] - left["instruction_count"],
        "byte_count_delta": (
            right["byte_count"] - left["byte_count"]
            if right["byte_count"] is not None and left["byte_count"] is not None else None
        ),
        "selection_differences": differences,
        "mca": None,
    }
    if mca_runner is not None:
        report["mca"] = {"before": mca_runner(before), "after": mca_runner(after)}
    elif analyze_cpu is not None:
        from asm_mcp.analysis.llvm_mca import analyze_assembly

        report["mca"] = {
            "before": analyze_assembly(
                before if isinstance(before, str) else _decoded_sequence(left),
                architecture=architecture, cpu=analyze_cpu, syntax=syntax,
                iterations=iterations, runner=runner,
            ),
            "after": analyze_assembly(
                after if isinstance(after, str) else _decoded_sequence(right),
                architecture=architecture, cpu=analyze_cpu, syntax=syntax,
                iterations=iterations, runner=runner,
            ),
        }
    return report



def _decoded_sequence(census: dict[str, Any]) -> str:
    lines = []
    for item in census["instructions"]:
        mnemonic = item["mnemonic"]
        operands = item["operands"]
        if mnemonic.startswith(("j", "loop", "call")):
            operands = re.sub(r"^(?:0x[0-9a-fA-F]+|[0-9]+)(?:\s+<[^>]*>)?$",
                              ".Lasm_mcp_branch", operands)
        lines.append(f"{mnemonic} {operands}".rstrip())
    lines.append(".Lasm_mcp_branch:")
    return "\n".join(lines)

def compare_compilers(
    source: str,
    configurations: Iterable[Any],
    *,
    analyze_cpu: str | None = None,
    iterations: int = 100,
    runner: Any = None,
) -> dict[str, Any]:
    """
    Compile source with each configuration and compare the generated code.

    :param source: C or C++ source compiled out of process.
    :param configurations: Compiler option mappings, with optional names and exact versions.
    :param analyze_cpu: Optional CPU model for static MCA analysis.
    :param iterations: Requested simulation iterations per MCA region.
    :param runner: Optional shared tool runner.
    :return: Pairwise comparison reports for supplied compiler outputs.
    """
    from asm_mcp.toolchain.compiler import compile_source
    from asm_mcp.toolchain.disassembler import disassemble_object

    configs = list(configurations)
    if len(configs) < 2:
        raise ValueError("at least two compiler configurations are required")
    if len(configs) > 8:
        raise ValueError("at most eight compiler configurations are supported")
    allowed = {"name", "compiler", "language", "standard", "optimization",
               "architecture", "cpu", "features", "syntax", "version"}
    if any(not isinstance(config, dict) or set(config) - allowed for config in configs):
        raise ValueError("compiler configurations contain unsupported options")
    compiled = []
    for index, config in enumerate(configs):
        options = {key: value for key, value in config.items() if key != "name"}
        output = compile_source(source, outputs=("assembly", "object"), runner=runner, **options)
        decoded = disassemble_object(output["object"], syntax="intel", runner=runner)
        compiled.append({"name": str(config.get("name", index)),
                         "instructions": decoded["instructions"],
                         "assembly": output["assembly"], "tool": output["tool"],
                         "version": output["version"], "diagnostics": output["diagnostics"]})
    if analyze_cpu is not None:
        from asm_mcp.analysis.llvm_mca import analyze_assembly

        for config in compiled:
            config["mca"] = analyze_assembly(
                _decoded_sequence(instruction_census(config["instructions"])),
                cpu=analyze_cpu, syntax="intel", iterations=iterations, runner=runner,
            )
    return {
        "configurations": [
            {"name": config["name"], "tool": config["tool"], "version": config["version"],
             "diagnostics": config["diagnostics"], "assembly": config["assembly"],
             "census": instruction_census(config["instructions"])}
            for config in compiled
        ],
        "comparisons": [
            {"left": compiled[0]["name"], "right": compiled[index]["name"],
             **compare_assembly(
                 compiled[0]["instructions"], compiled[index]["instructions"],
                 runner=runner,
             ),
             "mca": {"before": compiled[0]["mca"], "after": compiled[index]["mca"]}
             if analyze_cpu is not None else None}
            for index in range(1, len(compiled))
        ],
    }
