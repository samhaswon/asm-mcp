"""Structured LLVM MCA analysis."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from asm_mcp.errors import ToolchainError
from asm_mcp.toolchain.assembler import validate_assembly

if TYPE_CHECKING:
    from asm_mcp.toolchain.subprocesses import ToolRunner

_ALLOWED_VIEWS = {
    "instruction_info", "resource_pressure", "timeline", "bottlenecks",
    "dispatch_stats", "scheduler_stats",
}
_SUPPORTED_ARCHITECTURES = {"x86_64"}


def analyze_assembly(
    source: str,
    *,
    architecture: str = "x86_64",
    cpu: str = "skylake",
    syntax: str = "intel",
    iterations: int = 100,
    include: tuple[str, ...] = ("instruction_info", "resource_pressure"),
    runner: ToolRunner | None = None,
) -> dict[str, Any]:
    """
    Analyze validated assembly with LLVM MCA.

    :param source: Assembly source text.
    :param architecture: LLVM target architecture.
    :param cpu: LLVM target CPU model.
    :param syntax: Assembly syntax, either ``intel`` or ``att``.
    :param iterations: Number of simulated iterations.
    :param include: Views: instruction_info, resource_pressure, timeline, bottlenecks.
    :param runner: Optional shared tool runner.
    :returns: Structured, explicitly modeled analysis results.
    :raises ValueError: If input, target, or view options are invalid.
    :raises ToolchainError: If LLVM MCA is unavailable or returns invalid output.

    LLVM MCA 18 includes timeline statistics in JSON. Bottleneck analysis is
    text-only in LLVM MCA 18, so it is returned as a labeled text report.
    Scheduler statistics are also text-only in this LLVM MCA version.
    """
    if syntax not in {"intel", "att"}:
        raise ValueError("syntax must be 'intel' or 'att'")
    if not isinstance(architecture, str) or architecture not in _SUPPORTED_ARCHITECTURES:
        raise ValueError("architecture must be 'x86_64'")
    if (
        not isinstance(cpu, str)
        or not re.fullmatch(r"[A-Za-z0-9_.+-]+", cpu)
        or cpu.lower() in {"native", "help"}
    ):
        raise ValueError("invalid CPU")
    if (
        isinstance(iterations, bool)
        or not isinstance(iterations, int)
        or not 1 <= iterations <= 10000
    ):
        raise ValueError("iterations must be an integer from 1 through 10000")
    if len(set(include)) != len(include) or not set(include) <= _ALLOWED_VIEWS:
        raise ValueError(
            "include must contain unique supported view names"
        )
    try:
        validated = validate_assembly(source, syntax=syntax)
    except ValueError as error:
        raise ValueError(str(error)) from error
    if runner is None:
        from asm_mcp.toolchain.subprocesses import ToolRunner

        runner = ToolRunner()

    output_variant = "--output-asm-variant=1" if syntax == "intel" else "--output-asm-variant=0"
    arguments = [
        "--json",
        "--march=x86-64",
        f"--mcpu={cpu}",
        f"--iterations={iterations}",
        output_variant,
        "input.s",
    ]
    if syntax == "intel":
        validated = ".intel_syntax noprefix\n" + validated
    else:
        validated = ".att_syntax\n" + validated
    if "timeline" in include:
        arguments.insert(-1, "--timeline")
    if "dispatch_stats" in include:
        arguments.insert(-1, "--dispatch-stats")
    try:
        with runner.workspace() as directory:
            Path(directory, "input.s").write_text(validated, encoding="utf-8")
            result = runner.run("llvm-mca", arguments, directory=directory, check=False)
    except (OSError, ToolchainError) as error:
        raise ToolchainError(str(error)) from error
    stderr = result.stderr.decode("utf-8", errors="replace").strip()
    if result.returncode or re.search(r"(?m)(?:^|:\s)error:", stderr):
        raise ToolchainError(stderr or "LLVM MCA rejected the input")
    try:
        raw = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError) as error:
        raise ToolchainError("LLVM MCA returned malformed JSON") from error
    analysis = _validate_result(raw, cpu, include, result.tool.version, stderr)
    text_views = [view for view in ("bottlenecks", "scheduler_stats") if view in include]
    if text_views:
        version_match = re.search(r"\bversion\s+(\d+)", result.tool.version, re.IGNORECASE)
        if version_match is None or version_match.group(1) != "18":
            raise ToolchainError(
                "LLVM MCA text views are supported only with the validated LLVM 18 report format"
            )
        text_arguments = [
            "--march=x86-64", f"--mcpu={cpu}", f"--iterations={iterations}", output_variant,
        ]
        if "bottlenecks" in text_views:
            text_arguments.append("--bottleneck-analysis")
        if "scheduler_stats" in text_views:
            text_arguments.append("--scheduler-stats")
        text_arguments.append("input.s")
        try:
            with runner.workspace() as directory:
                Path(directory, "input.s").write_text(validated, encoding="utf-8")
                text_result = runner.run(
                    "llvm-mca", text_arguments, directory=directory, check=False
                )
        except (OSError, ToolchainError) as error:
            raise ToolchainError(str(error)) from error
        text_stderr = text_result.stderr.decode("utf-8", errors="replace").strip()
        if text_result.returncode or re.search(r"(?m)(?:^|:\s)error:", text_stderr):
            raise ToolchainError(text_stderr or "LLVM MCA text report failed")
        report = text_result.stdout.decode("utf-8", errors="replace")
        analysis["text_views"] = {
            "format": "llvm-mca-text",
            "tool_version": text_result.tool.version,
            "views": text_views,
            "regions": _split_region_reports(report, analysis["regions"]),
            "diagnostics": text_stderr,
        }
    return analysis


def _split_region_reports(report: str, regions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Associate LLVM MCA's named text sections with corresponding regions.
    """
    matches = list(re.finditer(r"(?m)^\[(\d+)\] Code Region - (.*)$", report))
    if matches and len(matches) == len(regions):
        return [
            {
                "index": int(match.group(1)),
                "name": match.group(2),
                "text": report[
                    match.start():matches[index + 1].start()
                    if index + 1 < len(matches)
                    else len(report)
                ].strip(),
            }
            for index, match in enumerate(matches)
        ]
    if len(regions) == 1:
        return [{"index": 0, "name": regions[0]["name"], "text": report.strip()}]
    return [{"index": None, "name": None, "text": report.strip()}]


def _validate_result(
    raw: Any,
    requested_cpu: str,
    include: tuple[str, ...] = (),
    tool_version: str = "",
    diagnostics: str = "",
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ToolchainError("LLVM MCA JSON root must be an object")
    target = raw.get("TargetInfo")
    regions = raw.get("CodeRegions")
    if not isinstance(target, dict) or not isinstance(regions, list) or not regions:
        raise ToolchainError("LLVM MCA JSON is missing target information or code regions")
    actual_cpu = target.get("CPUName")
    resources = target.get("Resources")
    if not isinstance(actual_cpu, str) or actual_cpu != requested_cpu:
        raise ToolchainError("LLVM MCA selected a different CPU model than requested")
    if not isinstance(resources, list) or not all(isinstance(item, str) for item in resources):
        raise ToolchainError("LLVM MCA target resource information has an invalid schema")
    parsed_regions = []
    for index, region in enumerate(regions):
        if not isinstance(region, dict) or not isinstance(region.get("Instructions"), list):
            raise ToolchainError(f"LLVM MCA code region {index} is malformed")
        instructions = region["Instructions"]
        info_view = region.get("InstructionInfoView", {})
        info = info_view.get("InstructionList", []) if isinstance(info_view, dict) else None
        if not isinstance(info, list) or len(info) != len(instructions):
            raise ToolchainError(f"LLVM MCA instruction data is inconsistent in region {index}")
        summary = region.get("SummaryView")
        if not isinstance(summary, dict):
            raise ToolchainError(f"LLVM MCA summary is missing in region {index}")
        metric_names = (
            "BlockRThroughput", "IPC", "Instructions", "Iterations", "TotalCycles", "TotaluOps"
        )
        metrics = {}
        for name in metric_names:
            value = summary.get(name)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ToolchainError(f"LLVM MCA summary is missing {name}")
            if not math.isfinite(value) or value < 0:
                raise ToolchainError(f"LLVM MCA summary has invalid {name}")
            metrics[name] = value
        for name in ("uOpsPerCycle", "DispatchWidth"):
            value = summary.get(name)
            if type(value) in (int, float) and math.isfinite(value) and value >= 0:
                metrics[name] = value
        if "uOpsPerCycle" not in metrics and metrics["TotalCycles"]:
            metrics["uOpsPerCycle"] = metrics["TotaluOps"] / metrics["TotalCycles"]
        census: dict[str, int] = {}
        for instruction in instructions:
            if not isinstance(instruction, str):
                raise ToolchainError("LLVM MCA instruction census contains invalid data")
            text = instruction.strip()
            if text:
                mnemonic = text.split(None, 1)[0].lower()
                census[mnemonic] = census.get(mnemonic, 0) + 1
        parsed_regions.append({
            "name": region.get("Name", ""),
            "instruction_count": len(instructions),
            "instructions": instructions,
            "instruction_census": dict(sorted(census.items())),
            "metrics": metrics,
            "instruction_info": info if "instruction_info" in include else [],
            "resource_pressure": (
                region.get("ResourcePressureView") if "resource_pressure" in include else None
            ),
            "optional_views": {
                key: region[key]
                for key in ("TimelineView", "DispatchStatistics")
                if key in region and (
                    (key == "TimelineView" and "timeline" in include)
                    or (key == "DispatchStatistics" and "dispatch_stats" in include)
                )
            } if include else {},
            "modeled": True,
        })
    return {
        "model": "llvm-mca",
        "modeled": True,
        "measured": False,
        "cpu": actual_cpu,
        "requested_cpu": requested_cpu,
        "tool_version": tool_version,
        "diagnostics": diagnostics,
        "resources": resources,
        "regions": parsed_regions,
        "simulation_parameters": raw.get("SimulationParameters", {}),
    }
