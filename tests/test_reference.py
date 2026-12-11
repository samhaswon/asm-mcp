from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from asm_mcp import ReferenceDatabase, ReferenceError, build_database, validate_dataset
from asm_mcp.analysis.instruction_census import instruction_census

FIXTURES = Path(__file__).parent / "fixtures"
INTEL = FIXTURES / "intel_intrinsics_sample.xml"
UOPS = FIXTURES / "uops_sample.xml"


class ReferenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = self.enterContext(TemporaryDirectory())
        self.path = Path(self.directory) / "test ? snapshot.sqlite3"

    def test_validation_and_provenance(self) -> None:
        checksum = sha256(INTEL.read_bytes()).hexdigest()
        validated = validate_dataset("intel", INTEL, sha256=checksum.upper())
        manifests = build_database(self.path, intel=INTEL, intel_sha256=checksum)
        with ReferenceDatabase(self.path) as database:
            self.assertEqual(manifests, database.dataset_info())
            self.assertEqual(database.dataset_info(), [validated])
            with self.assertRaisesRegex(ReferenceError, "uops dataset is unavailable"):
                database.get_instruction("ADD")
        self.assertEqual(validated["schema_version"], 1)
        self.assertEqual(validated["record_count"], 3)

    def test_failed_build_preserves_active_snapshot(self) -> None:
        build_database(self.path, intel=INTEL)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ReferenceError, "SHA-256 mismatch"):
            build_database(self.path, intel=INTEL, intel_sha256="0" * 64)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_invalid_documents(self) -> None:
        invalid = Path(self.directory) / "invalid.xml"
        invalid.write_text("<intrinsics_list><intrinsic")
        with self.assertRaises(ReferenceError):
            validate_dataset("intel", invalid)
        invalid.write_bytes(
            '<?xml version="1.0" encoding="UTF-16"?>'
            '<!DOCTYPE root [<!ENTITY value "expanded">]>'
            '<root>&value;</root>'.encode("utf-16")
        )
        with self.assertRaisesRegex(ReferenceError, "document type"):
            validate_dataset("uops", invalid)
        with self.assertRaisesRegex(ReferenceError, "root element"):
            validate_dataset("uops", INTEL)

    def test_runtime_is_read_only_and_open_readers_keep_their_snapshot(self) -> None:
        build_database(self.path, intel=INTEL)
        with ReferenceDatabase(self.path) as first:
            with self.assertRaises(sqlite3.OperationalError):
                first._con.execute("DELETE FROM datasets")
            build_database(self.path, uops=UOPS)
            self.assertEqual(first.dataset_info()[0]["source"], "intel")
            self.assertEqual(first.get_intrinsic("_mm_add_ps")["header"], "xmmintrin.h")
            with ReferenceDatabase(self.path) as second:
                self.assertEqual(second.dataset_info()[0]["source"], "uops")

    def test_simultaneous_builds_publish_complete_snapshots(self) -> None:
        with ThreadPoolExecutor(max_workers=2) as workers:
            intel = workers.submit(build_database, self.path, intel=INTEL)
            uops = workers.submit(build_database, self.path, uops=UOPS)
            self.assertEqual(intel.result()[0]["source"], "intel")
            self.assertEqual(uops.result()[0]["source"], "uops")
        with ReferenceDatabase(self.path) as database:
            manifests = database.dataset_info()
            self.assertEqual(len(manifests), 1)
            self.assertIn(manifests[0]["source"], ("intel", "uops"))

    def test_fts_filters_and_pagination(self) -> None:
        build_database(self.path, intel=INTEL, uops=UOPS)
        with ReferenceDatabase(self.path) as database:
            match = database.search_intrinsics(
                "packed floating point", isa_extensions=["sse", "sse2"],
                vector_width=128, input_types=["__m128"],
            )["results"]
            self.assertEqual([item["name"] for item in match], ["_mm_add_ps"])
            self.assertEqual(database.get_intrinsic(match[0]["id"])["name"], "_mm_add_ps")
            self.assertEqual(database.search_intrinsics('"""* NEAR() ) !')["results"], [])
            summaries = database.search_instructions(limit=1)
            next_page = database.search_instructions(limit=1, offset=summaries["next_offset"])
            self.assertNotEqual(summaries["results"][0]["id"], next_page["results"][0]["id"])
            self.assertEqual(database.search_instructions(limit=1), summaries)
            memory = database.search_instructions(memory_operand=True)["results"]
            self.assertEqual([item["mnemonic"] for item in memory], ["MOV"])
            with self.assertRaisesRegex(ReferenceError, "limit must be"):
                database.search_instructions(limit=101)

    def test_performance_uses_exact_microarchitecture_and_form(self) -> None:
        build_database(self.path, uops=UOPS)
        with ReferenceDatabase(self.path) as database:
            forms = database.get_instruction("add")["forms"]
            self.assertEqual(forms[0]["xed_form"], "ADD_GPRv_GPRv")
            self.assertEqual(database.get_instruction(forms[0]["id"])["forms"], forms)
            output = database.get_performance(forms[0]["id"], "skylake")
            self.assertEqual(output["microarchitecture"], "SKL")
            modeled, measured = output["forms"][0]["performance"]
            self.assertEqual((modeled["kind"], measured["kind"]), ("modeled", "measured"))
            self.assertEqual(measured["metrics"]["ports"], "1*p015")
            self.assertEqual(len(measured["metrics"]["latencies"]), 2)
            self.assertEqual(database.get_performance("MOV", "SKL")["forms"][0]["performance"], [])
            with self.assertRaisesRegex(ReferenceError, "unknown microarchitecture"):
                database.get_performance("ADD", "SKX")

    def test_reference_coverage_methods_keep_evidence_scoped(self) -> None:
        build_database(self.path, intel=INTEL, uops=UOPS)
        with ReferenceDatabase(self.path) as database:
            extensions = {item["name"].casefold(): item["available_in"]
                          for item in database.list_isa_extensions()}
            self.assertIn("intel_intrinsics", extensions["sse"])
            self.assertIn("uops_instruction_forms", extensions["base"])

            features = database.get_cpu_features("skylake")
            self.assertFalse(features["authoritative_feature_data_available"])
            self.assertIsNone(features["authoritative_features"])
            self.assertEqual(
                features["measured_instruction_feature_evidence"],
                [{"feature": "I86", "measured_form_count": 1}],
            )

            comparison = database.compare_performance("ADD", ["SKL", "skylake"])
            self.assertEqual(len(comparison["comparisons"]), 2)
            self.assertEqual(
                comparison["comparisons"][0]["forms"][0]["performance"],
                comparison["comparisons"][1]["forms"][0]["performance"],
            )
            missing = database.compare_performance("MOV", ["SKL"])
            self.assertEqual(missing["comparisons"][0]["forms"][0]["performance"], [])
            with self.assertRaisesRegex(ReferenceError, "between 1 and 16"):
                database.compare_performance("ADD", [])

    def test_decorated_forms_resolve_in_att_census_and_filters(self) -> None:
        build_database(self.path, uops=UOPS)
        with ReferenceDatabase(self.path) as database:
            report = instruction_census(
                [{"mnemonic": "addq", "operands": "%rbx, %rax", "bytes": "4801d8"}],
                syntax="att", reference=database,
            )
            self.assertEqual(report["form_counts"], {"ADD_GPRv_GPRv": 1})
            report = instruction_census(
                [{"mnemonic": "movq", "operands": "(%rax), %rbx", "bytes": "488b18"}],
                syntax="att", reference=database,
            )
            self.assertEqual(report["memory_operation_counts"], {"unknown": 1})
            self.assertEqual(report["operand_width_counts"], {"64": 2})
            results = database.search_instructions(
                isa_extensions=["BASE"], operand_types=["float64"],
            )["results"]
            self.assertEqual([item["mnemonic"] for item in results], ["MOV"])

    def test_same_name_variants_and_ambiguous_exact_mappings(self) -> None:
        intel = self.path.with_suffix(".intel.xml")
        intel.write_text("""
            <intrinsics_list>
              <intrinsic name="sample"><return type="int"/><CPUID>SSE</CPUID>
                <instruction name="TEST" xed="TEST_EXAMPLE"/></intrinsic>
              <intrinsic name="sample"><return type="int"/><CPUID>SSE2</CPUID>
                <instruction name="TEST" xed="TEST_MISSING"/></intrinsic>
            </intrinsics_list>
        """)
        uops = self.path.with_suffix(".uops.xml")
        uops.write_text("""
            <root><extension name="BASE">
              <instruction asm="TEST" iform="TEST_EXAMPLE" extension="BASE" opcode="AA">
                <operand idx="1" type="reg" width="256" xtype="u8">YMM0,YMM1</operand>
                <architecture name="SKL">
                  <measurement TP_unrolled="0.5">
                    <latency start_op="1" target_op="1" cycles="2"/>
                  </measurement>
                </architecture>
              </instruction>
              <instruction asm="TEST" iform="TEST_EXAMPLE" extension="BASE" opcode="BB">
                <operand idx="1" type="mem" width="256" xtype="u8" memory-prefix="ymmword ptr"/>
                <architecture name="SKL">
                  <measurement TP_unrolled="1">
                    <latency start_op="1" target_op="1" cycles_addr="3"
                      cycles_addr_is_upper_bound="1"/>
                  </measurement>
                </architecture>
              </instruction>
              <instruction asm="TEST" iform="TEST_OTHER" extension="BASE" opcode="CC"/>
            </extension></root>
        """)
        build_database(self.path, intel=intel, uops=uops)
        with ReferenceDatabase(self.path) as database:
            variants = database.get_intrinsic("sample")["variants"]
            by_feature = {variant["features"][0]: variant for variant in variants}
            ambiguous = by_feature["SSE"]["mappings"][0]
            self.assertEqual(ambiguous["status"], "ambiguous")
            self.assertEqual(len(ambiguous["form_ids"]), 2)
            self.assertEqual(by_feature["SSE2"]["mappings"][0]["status"], "unmatched")
            self.assertEqual(len(database.get_instruction("TEST")["forms"]), 3)
            self.assertEqual(len(database.get_instruction("TEST_EXAMPLE")["forms"]), 2)
            self.assertEqual(database.search_intrinsics(isa_extensions=["SSE2"])["results"][0]
                             ["id"], by_feature["SSE2"]["id"])
            applicable = database.search_instructions(
                "test", vector_width=256, operand_types=["uint8"], microarchitecture="SKL"
            )["results"]
            self.assertEqual({item["id"] for item in applicable}, set(ambiguous["form_ids"]))
            measurements = database.get_performance("TEST_EXAMPLE", "SKL")["forms"]
            metrics = [item["performance"][0]["metrics"] for item in measurements]
            self.assertEqual({metric["TP_unrolled"] for metric in metrics}, {0.5, 1})
            bounds = [item for metric in metrics for item in metric["latencies"]
                      if "cycles_addr_is_upper_bound" in item]
            self.assertEqual(bounds[0]["cycles_addr"], 3)
            self.assertIs(bounds[0]["cycles_addr_is_upper_bound"], True)
            self.assertTrue(all(metric["uops"] is None for metric in metrics))


if __name__ == "__main__":
    unittest.main()
