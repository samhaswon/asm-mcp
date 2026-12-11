"""Tests for the Intel Intrinsics Guide importer."""

from pathlib import Path
import tempfile
import unittest

from asm_mcp.importers.intel import parse


FIXTURE = Path(__file__).parents[1] / "fixtures" / "intel_intrinsics_sample.xml"


class IntelImporterTests(unittest.TestCase):
    def test_parse_fixture_records_and_metadata(self) -> None:
        metadata: dict[str, str] = {}

        records = list(parse(FIXTURE, metadata))

        self.assertEqual(metadata, {"version": "3.6.9", "publication_date": "07/12/2024"})
        self.assertEqual(len(records), 3)
        add = records[0]
        self.assertEqual(add["name"], "_mm_add_ps")
        self.assertEqual(add["features"], ["SSE", "SSE2"])
        self.assertEqual(add["return_type"], "__m128")
        self.assertEqual(add["parameters"][0]["varname"], "a")
        self.assertEqual(add["mappings"][0]["xed_form"], "ADDPS_XMM_XMM")
        self.assertEqual(add["mappings"][1]["mnemonic"], "VADDPS")
        self.assertEqual(add["performance"][0]["latency"], 4.0)
        self.assertEqual(add["performance"][0]["throughput"], 0.5)
        self.assertEqual(add["performance"][1]["microarchitecture"], "SKX")
        self.assertIsNone(add["performance"][1]["throughput"])
        self.assertEqual(records[1]["return_type"], "int")
        self.assertEqual(records[2]["instruction_sequence"], ["FIRST", "SECOND"])
        self.assertTrue(records[2]["sequence"])
        self.assertEqual(records[2]["header"], "immintrin.h")

    def test_missing_name_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nameless.xml"
            path.write_text("<intrinsics_list><intrinsic /></intrinsics_list>")

            with self.assertRaisesRegex(ValueError, "has no name"):
                list(parse(path, {}))

    def test_nonfinite_performance_metric_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "performance.xml"
            path.write_text(
                '<intrinsics_list><intrinsic name="x"><perf>'
                '<architecture name="A" latency="nan" throughput="inf" />'
                '</perf></intrinsic></intrinsics_list>'
            )

            record = next(parse(path, {}))

        self.assertIsNone(record["performance"][0]["latency"])
        self.assertIsNone(record["performance"][0]["throughput"])


if __name__ == "__main__":
    unittest.main()
