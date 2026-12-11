"""Tests for the subprocess boundary shared by the native tool adapters."""

import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from asm_mcp.errors import ToolchainError
from asm_mcp.toolchain.discovery import Tool, discover_tool
from asm_mcp.toolchain.subprocesses import ToolLimits, ToolRunner


class ToolLimitsTests(unittest.TestCase):
    def test_timeout_and_output_limit(self) -> None:
        fixture_tool = Tool("fixture", Path(sys.executable), "test")
        with patch(
            "asm_mcp.toolchain.subprocesses.discover_tool", return_value=fixture_tool,
        ), patch(
            "asm_mcp.toolchain.subprocesses._sandbox_command",
            side_effect=lambda _tool, _limits, _path, _outputs, args, _fd: [
                sys.executable, "-c", *args,
            ],
        ):
            short = ToolRunner(ToolLimits(timeout_seconds=0.15))
            with short.workspace() as directory:
                with self.assertRaisesRegex(ToolchainError, "time limit"):
                    short.run("fixture", ["import time; time.sleep(5)"], directory=directory)
            limited = ToolRunner(ToolLimits(output_bytes=128))
            with limited.workspace() as directory:
                with self.assertRaisesRegex(ToolchainError, "output limit"):
                    limited.run("fixture", ["print('x' * 1024)"], directory=directory)

    def test_staging_rejects_invalid_input_without_invocation(self) -> None:
        runner = ToolRunner(ToolLimits(input_bytes=8))
        with patch("asm_mcp.toolchain.subprocesses.discover_tool"):
            with runner.workspace() as directory:
                stage = directory
                (directory / "large.bin").write_bytes(b"x" * 9)
                with self.assertRaisesRegex(ToolchainError, "input exceeds"):
                    runner.run("fixture", [], directory=directory)
                (directory / "large.bin").unlink()
                (directory / "link").symlink_to("missing")
                with self.assertRaisesRegex(ToolchainError, "regular file"):
                    runner.run("fixture", [], directory=directory)
        self.assertFalse(stage.exists())

    def test_native_process_cannot_create_more_namespaces(self) -> None:
        runner = ToolRunner()
        python = Tool("fixture", Path("/usr/bin/python3"), "test")
        source = (
            "import ctypes, errno; "
            "libc = ctypes.CDLL(None, use_errno=True); "
            "assert libc.unshare(0) == -1 and ctypes.get_errno() == errno.EPERM"
        )
        if not Path("/usr/bin/bwrap").exists() or not python.path.exists():
            self.skipTest("sandbox prerequisites are unavailable")
        with runner.workspace() as directory, patch(
            "asm_mcp.toolchain.subprocesses.discover_tool", return_value=python,
        ):
            try:
                runner.run("fixture", ["-c", source], directory=directory)
            except ToolchainError as error:
                if "bwrap:" in str(error):
                    self.skipTest(str(error))
                raise

    def test_unknown_executable(self) -> None:
        with self.assertRaisesRegex(ToolchainError, "unsupported tool"):
            discover_tool("/usr/bin/true")


class SandboxIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        if not Path("/usr/bin/bwrap").exists():
            self.skipTest("bubblewrap is unavailable")
        try:
            discover_tool("llvm-mc")
        except ToolchainError as error:
            self.skipTest(str(error))
        self.runner = ToolRunner()
        with self.runner.workspace() as directory:
            try:
                self.runner.run("llvm-mc", ["--version"], directory=directory)
            except ToolchainError as error:
                if "bwrap:" in str(error):
                    self.skipTest(str(error))
                raise

    def test_sandbox_cannot_read_host_fixture(self) -> None:
        with TemporaryDirectory() as host_dir, self.runner.workspace() as directory:
            private_file = Path(host_dir) / "host-only.s"
            private_file.write_text("nop\n", encoding="utf-8")
            (directory / "input.s").write_text(f'.include "{private_file}"\n', encoding="utf-8")
            result = self.runner.run(
                "llvm-mc", ["-triple=x86_64-unknown-linux-gnu", "input.s"],
                directory=directory, check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Could not find include file", result.stderr)

    def test_scratch_quota_and_artifact_return(self) -> None:
        limited = ToolRunner(ToolLimits(temporary_bytes=os.sysconf("SC_PAGESIZE") * 4))
        with limited.workspace() as directory:
            source = directory / "input.s"
            source.write_text(".text\nnop\n", encoding="utf-8")
            args = ["-triple=x86_64-unknown-linux-gnu", "-filetype=obj",
                    "input.s", "-o", "object.o"]
            result = limited.run("llvm-mc", args, directory=directory, outputs=("object.o",))
            self.assertEqual(result.stdout, b"")
            self.assertTrue((directory / "object.o").read_bytes().startswith(b"\x7fELF"))
            (directory / "object.o").unlink()
            source.write_text(".text\n.space 65536\n", encoding="utf-8")
            with self.assertRaisesRegex(ToolchainError, "No space left"):
                limited.run("llvm-mc", args, directory=directory, outputs=("object.o",))
            self.assertFalse((directory / "object.o").exists())
