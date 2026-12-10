"""Discovery of allowlisted Linux toolchain executables."""

from dataclasses import dataclass
from functools import lru_cache
from typing import Any
import os
from pathlib import Path
import re
import subprocess

from asm_mcp.errors import ToolchainError


_TOOL_NAMES = ("gcc", "g++", "clang", "clang++", "llvm-mc", "llvm-objdump",
               "llvm-readobj", "llvm-mca")
_COMPILERS = frozenset(_TOOL_NAMES[:4])
_LLVM_NAMES = frozenset(_TOOL_NAMES[2:])
_VERSION_SUFFIX = re.compile(r"-(\d{1,3})$")
_SYSTEM_BIN = Path("/usr/bin")
_TOOL_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C"}


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    path: Path
    version: str

    @property
    def family(self) -> str:
        return _VERSION_SUFFIX.sub("", self.name)


def _executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _versioned(name: str) -> list[Path]:
    matches = [
        (int(match.group(1)), path) for path in _SYSTEM_BIN.glob(f"{name}-*")
        if (match := _VERSION_SUFFIX.fullmatch(path.name[len(name):]))
    ]
    return [path for _, path in sorted(matches, reverse=True)]


def _candidates(name: str) -> list[Path]:
    default = _SYSTEM_BIN / name
    if name in _LLVM_NAMES:
        return [_SYSTEM_BIN / f"{name}-18", default, *_versioned(name)]
    if name in _COMPILERS:
        return [default, *_versioned(name)]
    return [default]


@lru_cache(maxsize=64)
def discover_tool(name: str) -> Tool:
    """
    Find an allowlisted executable in the system toolchain and report its version.

    :param name: Supported tool name.
    :return: Executable path and full version banner.
    """
    if name not in _TOOL_NAMES and _VERSION_SUFFIX.sub("", name) not in _COMPILERS:
        raise ToolchainError(f"unsupported tool {name!r}")
    path = next((candidate for candidate in _candidates(name) if _executable(candidate)), None)
    if path is None:
        raise ToolchainError(f"{name} is unavailable in /usr/bin")
    try:
        result = subprocess.run(
            [path, "--version"], env=_TOOL_ENV, stdin=subprocess.DEVNULL,
            capture_output=True, check=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ToolchainError(f"could not identify installed {name}: {error}") from error
    version = result.stdout.decode("utf-8", errors="replace").strip()
    if not version:
        raise ToolchainError(f"{name} returned no version information")
    return Tool(name, path, version)


def list_tools() -> list[dict[str, Any]]:
    """
    Report installed tool versions and any unavailable backends.

    :return: One record per supported tool name.
    """
    records: list[dict[str, Any]] = []
    for name in _TOOL_NAMES:
        try:
            tool = discover_tool(name)
            record: dict[str, Any] = {"name": name, "available": True,
                                      "path": str(tool.path), "version": tool.version}
            if name in _COMPILERS:
                record["installed_versions"] = [
                    {"major": int(path.name.rsplit("-", 1)[1]), "path": str(path),
                     "version": discover_tool(path.name).version}
                    for path in _versioned(name) if _executable(path)
                ]
            records.append(record)
        except ToolchainError as error:
            records.append({"name": name, "available": False, "path": None,
                            "version": None, "reason": str(error)})
    return records
