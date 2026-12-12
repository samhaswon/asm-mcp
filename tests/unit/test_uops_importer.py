"""Tests for the local uops.info XML importer."""

from pathlib import Path
import unittest
from xml.etree.ElementTree import fromstring

from asm_mcp.importers.uops import _measurement, parse


FIXTURE = Path(__file__).parents[1] / "fixtures" / "uops_sample.xml"


class UopsImporterTests(unittest.TestCase):
    def test_parse_forms_and_preserve_measurement_sources(self) -> None:
        metadata: dict[str, str] = {}
        records = list(parse(FIXTURE, metadata))

        self.assertEqual(len(records), 2)
        self.assertEqual(metadata["version"], "sample-1")
        self.assertEqual(metadata["publication_date"], "2026-03-29")
        self.assertTrue(records[0]["source_id"].startswith("BASE:ADD_GPRv_GPRv:01:"))
        self.assertEqual(records[0]["mnemonic"], "ADD")
        self.assertEqual(records[0]["source_attributes"]["asm"], "{load} ADD")
        self.assertNotEqual(records[0]["source_id"], records[1]["source_id"])
        self.assertEqual(records[0]["operands"][0]["kind"], "register")
        self.assertEqual(records[0]["operands"][0]["element_type"], None)
        self.assertEqual(records[0]["performance"][0]["kind"], "modeled")
        self.assertEqual(records[0]["performance"][1]["kind"], "measured")
        measured = records[0]["performance"][1]
        self.assertEqual(measured["metrics"]["throughput"], 0.5)
        self.assertEqual(measured["metrics"]["throughput_method"], "TP_loop")
        self.assertEqual(
            measured["metrics"]["port_usage"], [{"count": 1, "ports": ["p0", "p1", "p5"]}]
        )
        self.assertEqual(measured["metrics"]["latencies"][0]["cycles"], 1)
        self.assertEqual(
            measured["metrics"]["latencies"][0]["source_attributes"]["start_op"], "1"
        )

    def test_rejects_non_uops_xml_root(self) -> None:
        with self.assertRaises(ValueError):
            list(parse(FIXTURE.with_name("intel_intrinsics_sample.xml"), {}))

    def test_named_resources_and_unrolled_throughput(self) -> None:
        element = fromstring('<measurement TP_unrolled="0.25" ports="1*p01+2*ALU+1*UNKNOWN"/>')
        metrics = _measurement(element, "sample", "measured")["metrics"]
        self.assertEqual(metrics["throughput"], 0.25)
        self.assertEqual(metrics["throughput_method"], "TP_unrolled")
        self.assertEqual(metrics["port_usage"], [
            {"count": 1, "ports": ["p0", "p1"]},
            {"count": 2, "ports": ["ALU"]},
            {"count": 1, "ports": ["UNKNOWN"]},
        ])


if __name__ == "__main__":
    unittest.main()
