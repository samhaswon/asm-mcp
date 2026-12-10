"""Discover the x86 target names advertised by the installed LLVM toolchain."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from asm_mcp.errors import ToolchainError

if TYPE_CHECKING:
    from asm_mcp.toolchain.subprocesses import ToolRunner

_ITEM = re.compile(r"^\s{2,}([\w.-]+)\s+-\s+(.*)$")


def list_targets(architecture: str = "x86_64", *, runner: ToolRunner | None = None
                 ) -> dict[str, Any]:
    """
    Return CPU and feature names advertised by LLVM MC for the supported target.

    :param architecture: Target architecture, currently x86_64.
    :param runner: Optional shared subprocess runner.
    :return: Target, installed LLVM version, and supported CPU and feature names.
    """
    if architecture != "x86_64":
        raise ValueError("only x86_64 is supported")
    if runner is None:
        from asm_mcp.toolchain.subprocesses import ToolRunner

        runner = ToolRunner()
    with runner.workspace() as directory:
        result = runner.run(
            "llvm-mc", ["-triple=x86_64-pc-linux-gnu", "-mcpu=help"], directory=directory,
        )
    cpu: list[str] = []
    features: list[str] = []
    output = (result.stdout + b"\n" + result.stderr).decode("utf-8", errors="replace")
    active: list[str] | None = None
    for line in output.splitlines():
        if line.startswith("Available CPUs"):
            active = cpu
        elif line.startswith("Available features"):
            active = features
        elif active is not None and (match := _ITEM.fullmatch(line)):
            active.append(match.group(1))
    if not cpu or not features:
        raise ToolchainError("LLVM MC returned an unrecognized target list")
    return {
        "architecture": architecture,
        "tool": result.tool.name,
        "version": result.tool.version,
        "cpu_models": sorted(set(cpu) - {"native", "help"}),
        "isa_features": sorted(set(features)),
    }
