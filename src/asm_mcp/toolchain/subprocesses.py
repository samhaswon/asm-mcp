"""Linux subprocess isolation and bounded tool I/O."""

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import struct
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from asm_mcp.errors import ToolchainError
from asm_mcp.toolchain.discovery import Tool, discover_tool
from asm_mcp.toolchain.seccomp import Comparison, MASKED_EQUAL, UNAVAILABLE, syscall_filter

_BWRAP = Path("/usr/bin/bwrap")
_PYTHON = Path("/usr/bin/python3")
_LAUNCHER = Path(__file__).with_name("_sandbox.py").absolute()
_SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
_RUNTIME_DIRS = ("/usr/lib/x86_64-linux-gnu", "/usr/lib64")
_COMPILER_DIRS = ("/usr/include", "/usr/lib/gcc", "/usr/libexec/gcc")
# clone() namespace flags from Linux's sched.h, including CLONE_NEWTIME for completeness.
_CLONE_NEW_FLAGS = (0x80, 0x20000, 0x02000000, 0x04000000, 0x08000000,
                    0x10000000, 0x20000000, 0x40000000)


@dataclass(frozen=True, slots=True)
class ToolLimits:
    timeout_seconds: float = 12
    input_bytes: int = 4 * 1024 * 1024 + 4096
    output_bytes: int = 8 * 1024 * 1024
    memory_bytes: int = 768 * 1024 * 1024
    temporary_bytes: int = 32 * 1024 * 1024
    processes: int = 256

    def __post_init__(self) -> None:
        if (type(self.timeout_seconds) not in (int, float)
                or not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0):
            raise ValueError("timeout_seconds must be finite and positive")
        for name in ("input_bytes", "output_bytes", "memory_bytes",
                     "temporary_bytes", "processes"):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True, slots=True)
class ToolResult:
    tool: Tool
    returncode: int
    stdout: bytes
    stderr: bytes


def _readonly(args: list[str], path: Path) -> None:
    if path.exists():
        args.extend(("--ro-bind", str(path.resolve()), str(path)))


@contextmanager
def _namespace_filter() -> Iterator[int]:
    fd = os.memfd_create("asm-mcp-tool-filter")
    try:
        with syscall_filter() as policy:
            for name in (b"setns", b"unshare", b"mount", b"umount2", b"pivot_root",
                         b"fsopen", b"fsconfig", b"fsmount", b"fspick", b"open_tree",
                         b"move_mount", b"mount_setattr"):
                policy.deny(name)
            policy.deny(b"clone3", action=UNAVAILABLE)
            for flag in _CLONE_NEW_FLAGS:
                policy.deny(b"clone", Comparison(0, MASKED_EQUAL, flag, flag))
            policy.export(fd)
        yield fd
    except RuntimeError as error:
        raise ToolchainError(str(error)) from error
    finally:
        os.close(fd)


def _sandbox_command(tool: Tool, limits: ToolLimits, directory: Path, outputs: Sequence[str],
                     arguments: Sequence[str], seccomp_fd: int) -> list[str]:
    if not _BWRAP.is_file() or not _PYTHON.is_file():
        raise ToolchainError("tool execution requires /usr/bin/bwrap and /usr/bin/python3")
    command = [
        str(_BWRAP), "--unshare-user", "--unshare-pid", "--unshare-net",
        "--unshare-ipc", "--unshare-uts", "--seccomp", str(seccomp_fd),
        "--die-with-parent", "--cap-drop", "ALL", "--clearenv",
        "--setenv", "PATH", "/usr/bin", "--setenv", "LC_ALL", "C",
        "--setenv", "LANG", "C", "--setenv", "TMPDIR", "/work",
        "--dev", "/dev", "--size", str(limits.temporary_bytes), "--tmpfs", "/work",
        "--symlink", "work", "/tmp", "--chdir", "/work",
        "--ro-bind", str(directory), "/inputs",
        "--ro-bind", str(_LAUNCHER), "/asm-mcp-sandbox.py",
    ]
    for path in (*_RUNTIME_DIRS, str(_PYTHON)):
        _readonly(command, Path(path))
    if tool.family in {"gcc", "g++", "clang", "clang++"}:
        for path in _COMPILER_DIRS:
            _readonly(command, Path(path))
    if tool.family in {"gcc", "g++"}:
        _readonly(command, Path("/usr/bin/as"))
    python_name = _PYTHON.resolve().name
    _readonly(command, Path("/usr/lib") / python_name)
    resolved_tool = tool.path.resolve()
    _readonly(command, resolved_tool)
    if tool.path != resolved_tool:
        _readonly(command, tool.path)
    if resolved_tool.parent.parent.name.startswith("llvm-"):
        _readonly(command, resolved_tool.parent.parent / "lib")
        command.extend(("--setenv", "LD_LIBRARY_PATH", str(resolved_tool.parent.parent / "lib")))
    command.extend(("--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
                    "--symlink", "usr/lib64", "/lib64", "--remount-ro", "/dev",
                    "--remount-ro", "/"))
    command.extend((
        "--", str(_PYTHON), "-I", "-S", "/asm-mcp-sandbox.py",
        str(limits.memory_bytes), str(limits.processes),
        str(max(1, math.ceil(limits.timeout_seconds))), str(limits.output_bytes),
        str(len(outputs)), *outputs, str(tool.path), *arguments,
    ))
    return command


def _bounded_communication(process: subprocess.Popen, input_data: bytes,
                           limits: ToolLimits) -> tuple[bytes, bytes]:
    stdout, stderr, stdin = process.stdout, process.stderr, process.stdin
    assert stdout is not None and stderr is not None and stdin is not None
    buffers = [bytearray(), bytearray()]
    position = 0
    size = 0
    deadline = monotonic() + limits.timeout_seconds
    with selectors.DefaultSelector() as selector:
        selector.register(stdout, selectors.EVENT_READ, 0)
        selector.register(stderr, selectors.EVENT_READ, 1)
        if input_data:
            os.set_blocking(stdin.fileno(), False)
            selector.register(stdin, selectors.EVENT_WRITE, 2)
        else:
            stdin.close()
        while selector.get_map():
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise ToolchainError(f"tool exceeded the {limits.timeout_seconds:g}s time limit")
            for key, _ in selector.select(remaining):
                if key.data == 2:
                    try:
                        position += os.write(key.fd, input_data[position:position + 65536])
                    except BrokenPipeError:
                        position = len(input_data)
                    except BlockingIOError:
                        continue
                    if position == len(input_data):
                        selector.unregister(key.fileobj)
                        stdin.close()
                    continue
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                size += len(chunk)
                if size > limits.output_bytes:
                    raise ToolchainError(
                        f"tool exceeded the {limits.output_bytes}-byte output limit"
                    )
                buffers[key.data].extend(chunk)
    try:
        process.wait(timeout=max(0, deadline - monotonic()))
    except subprocess.TimeoutExpired as error:
        raise ToolchainError(f"tool exceeded the {limits.timeout_seconds:g}s time limit") from error
    return bytes(buffers[0]), bytes(buffers[1])


def _return_artifacts(stdout: bytes, directory: Path, outputs: Sequence[str]) -> bytes:
    header = 8 * len(outputs)
    if len(stdout) < header:
        raise ToolchainError("tool returned an incomplete output record")
    sizes = struct.unpack(f"!{len(outputs)}Q", stdout[-header:])
    position = len(stdout) - header - sum(sizes)
    if position < 0:
        raise ToolchainError("tool returned an invalid output record")
    original = stdout[:position]
    for name, size in zip(outputs, sizes, strict=True):
        with (directory / name).open("xb") as file:
            file.write(memoryview(stdout)[position:position + size])
        position += size
    return original


class ToolRunner:
    """
    Run installed tools using isolated namespaces and bounded per-request scratch space.

    :param limits: Limits for one subprocess invocation.
    """

    def __init__(self, limits: ToolLimits | None = None):
        self.limits = limits or ToolLimits()

    @contextmanager
    def workspace(self) -> Iterator[Path]:
        """
        Create a private host directory for request inputs and returned artifacts.

        :return: A context manager yielding the temporary staging directory.
        """
        with TemporaryDirectory(prefix="asm-mcp-tool-") as directory:
            yield Path(directory).resolve()

    def run(self, tool: str, arguments: Sequence[str], *, directory: Path,
            input_data: bytes = b"", check: bool = True,
            outputs: Sequence[str] = ()) -> ToolResult:
        """
        Run an installed backend with arguments already validated by its adapter.

        :param tool: A supported backend name.
        :param arguments: Backend arguments assembled by trusted application code.
        :param directory: Private staging directory containing only this request's input files.
        :param input_data: Bytes to pass on standard input.
        :param check: Raise an error on nonzero backend exit.
        :param outputs: Named artifacts to return to the staging directory.
        :return: Versioned tool result with bounded diagnostic and standard output bytes.
        """
        selected = discover_tool(tool)
        directory = directory.resolve()
        try:
            input_size = len(input_data)
            for path in directory.iterdir():
                info = path.lstat()
                if not _SAFE_NAME.fullmatch(path.name) or not stat.S_ISREG(info.st_mode):
                    raise ToolchainError("tool staging accepts only simple, regular file names")
                input_size += info.st_size
            if input_size > self.limits.input_bytes:
                raise ToolchainError(f"tool input exceeds {self.limits.input_bytes} bytes")
            if len(set(outputs)) != len(outputs) or any(
                not _SAFE_NAME.fullmatch(name) or (directory / name).exists() for name in outputs
            ):
                raise ToolchainError("tool output names must be simple, unique and absent on input")
            with _namespace_filter() as seccomp_fd:
                command = _sandbox_command(selected, self.limits, directory, outputs, arguments,
                                           seccomp_fd)
                with subprocess.Popen(
                    command, env={"PATH": "/usr/bin", "LC_ALL": "C"}, start_new_session=True,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    pass_fds=(seccomp_fd,),
                ) as process:
                    try:
                        stdout, stderr = _bounded_communication(process, input_data, self.limits)
                    except BaseException:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        process.wait()
                        raise
            if stderr.startswith(b"bwrap:") or (check and process.returncode):
                diagnostic = stderr.decode("utf-8", errors="replace").strip()
                raise ToolchainError(f"{tool} failed (exit {process.returncode}): {diagnostic}")
            if outputs and process.returncode == 0:
                stdout = _return_artifacts(stdout, directory, outputs)
            return ToolResult(selected, process.returncode, stdout, stderr)
        except OSError as error:
            raise ToolchainError(f"cannot run {tool}: {error}") from error
