"""CLI tests for toolchain commands."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from asm_mcp.cli import main


class ToolchainCliTests(unittest.TestCase):
    def run_cli(self, *arguments: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = main(list(arguments))
        return status, stdout.getvalue(), stderr.getvalue()

    def test_compile_json_encodes_binary_as_hex(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "input.c"
            source.write_text("int main(void) { return 0; }", encoding="utf-8")
            result = {"assembly": "main:\\n ret", "object": b"\x7fELF", "tool": "gcc"}
            with patch("asm_mcp.toolchain.compiler.compile_source", return_value=result):
                status, output, error = self.run_cli(
                    "--json", "compile", str(source), "--emit", "object"
                )
            self.assertEqual(status, 0, error)
            self.assertEqual(json.loads(output)["object"], "7f454c46")

    def test_compile_output_is_written_only_to_explicit_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "input.s"
            output_path = Path(temporary) / "out.o"
            source.write_text("nop", encoding="utf-8")
            result = {"object": b"object", "instructions": []}
            with patch("asm_mcp.toolchain.assembler.assemble", return_value=result):
                status, _, error = self.run_cli(
                    "assemble", str(source), "--output", str(output_path)
                )
            self.assertEqual(status, 0, error)
            self.assertEqual(output_path.read_bytes(), b"object")

    def test_assembly_compare_command(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            before = Path(temporary) / "before.s"
            after = Path(temporary) / "after.s"
            before.write_text("nop", encoding="utf-8")
            after.write_text("ret", encoding="utf-8")
            status, output, error = self.run_cli(
                "--json", "compare", "assembly", str(before), str(after)
            )
            self.assertEqual(status, 0, error)
            self.assertEqual(json.loads(output)["instruction_count_delta"], 0)

    def test_oversized_input_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "large.s"
            source.write_bytes(b"x" * (64 * 1024 + 1))
            status, output, error = self.run_cli("assemble", str(source))
            self.assertEqual(status, 1)
            self.assertEqual(output, "")
            self.assertIn("exceeds", error)


if __name__ == "__main__":
    unittest.main()
