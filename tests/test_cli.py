"""Command-line integration tests for the local Intel reference fixture."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from asm_mcp.cli import main


FIXTURES = Path(__file__).parent / "fixtures"
FIXTURE = FIXTURES / "intel_intrinsics_sample.xml"


class CliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "reference.sqlite3"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def run_cli(self, *arguments: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = main(["--database", str(self.database), *arguments])
        return status, stdout.getvalue(), stderr.getvalue()

    def test_build_and_query_intrinsic(self) -> None:
        status, output, error = self.run_cli("data", "build", "--intel", str(FIXTURE))
        self.assertEqual(status, 0, error)
        self.assertIn("record_count", output)

        status, output, error = self.run_cli(
            "--json", "intrinsic", "get", "_mm_add_ps"
        )
        self.assertEqual(status, 0, error)
        self.assertEqual(json.loads(output)["name"], "_mm_add_ps")

    def test_data_status_lists_imported_source(self) -> None:
        self.run_cli("data", "build", "--intel", str(FIXTURE))
        status, output, error = self.run_cli("data", "status")
        self.assertEqual(status, 0, error)
        self.assertIn("intel", output)

    def test_missing_intrinsic_is_nonzero_and_reported_on_stderr(self) -> None:
        self.run_cli("data", "build", "--intel", str(FIXTURE))
        status, output, error = self.run_cli("intrinsic", "get", "_mm_not_present")
        self.assertEqual(status, 1)
        self.assertEqual(output, "")
        self.assertIn("_mm_not_present", error)

    def test_build_and_query_uops(self) -> None:
        status, _, error = self.run_cli("data", "build", "--uops",
                                        str(FIXTURES / "uops_sample.xml"))
        self.assertEqual(status, 0, error)
        status, output, error = self.run_cli(
            "--json", "instruction", "search", "add", "--limit", "1"
        )
        self.assertEqual(status, 0, error)
        form_id = json.loads(output)["results"][0]["id"]
        status, output, error = self.run_cli(
            "--json", "performance", "get", form_id, "--cpu", "skylake"
        )
        self.assertEqual(status, 0, error)
        self.assertEqual(json.loads(output)["forms"][0]["id"], form_id)

    def test_validate_reports_dataset_metadata(self) -> None:
        status, output, error = self.run_cli("data", "validate", "intel", str(FIXTURE))
        self.assertEqual(status, 0, error)
        self.assertIn("record_count", output)


if __name__ == "__main__":
    unittest.main()
