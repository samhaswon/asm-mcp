"""Tests for structured LLVM MCA results."""

import json
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path

from asm_mcp.analysis.llvm_mca import analyze_assembly
from asm_mcp.errors import ToolchainError


def _payload(cpu="skylake"):
    return {
        "TargetInfo": {"CPUName": cpu, "Resources": ["SKLPort0"]},
        "SimulationParameters": {"-mcpu": cpu},
        "CodeRegions": [{
            "Name": "",
            "Instructions": ["add\trax, rbx", "add\trcx, rdx"],
            "InstructionInfoView": {"InstructionList": [
                {"Instruction": 0, "Latency": 1}, {"Instruction": 1, "Latency": 1}
            ]},
            "ResourcePressureView": {"ResourcePressureInfo": []},
            "SummaryView": {
                "BlockRThroughput": 0.5,
                "DispatchWidth": 6,
                "IPC": 2.0,
                "Instructions": 200,
                "Iterations": 100,
                "TotalCycles": 100,
                "TotaluOps": 200,
            },
        }],
    }


class _Result:
    returncode = 0
    stderr = b""

    def __init__(self, stdout):
        self.stdout = stdout
        self.tool = SimpleNamespace(version="LLVM 18.1.3")


class _Runner:
    def __init__(self, payload):
        self.payload = payload
        self.arguments = None

    def workspace(self):
        return tempfile.TemporaryDirectory()

    def run(self, tool, arguments, *, directory, check=True):
        self.arguments = (tool, arguments, Path(directory, "input.s").read_text())
        return _Result(json.dumps(self.payload).encode())


class LlvmMcaTests(unittest.TestCase):
    def test_structured_metrics_and_instruction_census(self):
        runner = _Runner(_payload())
        result = analyze_assembly("add rax, rbx\nadd rcx, rdx", runner=runner)
        self.assertEqual(result["cpu"], "skylake")
        self.assertTrue(result["modeled"])
        self.assertFalse(result["measured"])
        region = result["regions"][0]
        self.assertEqual(region["instruction_count"], 2)
        self.assertEqual(region["instruction_census"], {"add": 2})
        self.assertEqual(region["metrics"]["BlockRThroughput"], 0.5)
        self.assertEqual(region["metrics"]["uOpsPerCycle"], 2)
        self.assertEqual(region["metrics"]["DispatchWidth"], 6)
        self.assertEqual(runner.arguments[0], "llvm-mca")

    def test_rejects_cpu_fallback(self):
        with self.assertRaises(ToolchainError):
            analyze_assembly("nop", runner=_Runner(_payload(cpu="znver2")))

    def test_rejects_inconsistent_json(self):
        payload = _payload()
        payload["CodeRegions"][0]["SummaryView"].pop("IPC")
        with self.assertRaises(ToolchainError):
            analyze_assembly("nop", runner=_Runner(payload))

    def test_validates_syntax_and_views(self):
        with self.assertRaises(ValueError):
            analyze_assembly("nop", syntax="invalid", runner=_Runner(_payload()))
        with self.assertRaises(ValueError):
            analyze_assembly("nop", include=("unknown",), runner=_Runner(_payload()))


@unittest.skipUnless(shutil.which("llvm-mca-18"), "LLVM MCA 18 is unavailable")
class LlvmMcaIntegrationTests(unittest.TestCase):
    def test_live_intel_and_att_syntax_with_optional_views(self):
        intel = analyze_assembly(".intel_syntax noprefix\nadd rax, rbx")
        att = analyze_assembly(
            ".att_syntax\naddq %rbx, %rax",
            syntax="att",
            include=("instruction_info", "resource_pressure", "timeline"),
        )
        vector = analyze_assembly("vaddps ymm0, ymm1, ymm2")
        dispatch = analyze_assembly("nop", include=("dispatch_stats",))
        self.assertEqual(intel["cpu"], "skylake")
        self.assertEqual(intel["regions"][0]["instruction_census"], {"add": 1})
        self.assertEqual(vector["regions"][0]["instruction_census"], {"vaddps": 1})
        self.assertIn("TimelineView", att["regions"][0]["optional_views"])
        self.assertEqual(att["regions"][0]["instruction_census"], {"addq": 1})
        self.assertIsNotNone(att["regions"][0]["resource_pressure"])
        self.assertIn("DispatchStatistics", dispatch["regions"][0]["optional_views"])

    def test_live_unsupported_cpu_is_reported(self):
        with self.assertRaises(ToolchainError):
            analyze_assembly(".intel_syntax noprefix\nnop", cpu="not-a-real-cpu")
        with self.assertRaisesRegex(ToolchainError, "invalid operand"):
            analyze_assembly("nop\njne 0x10\nret")

    def test_live_bottleneck_and_scheduler_text_is_labeled_by_region(self):
        source = (
            ".intel_syntax noprefix\n"
            "# LLVM-MCA-BEGIN add_region\nadd rax, rbx\n# LLVM-MCA-END\n"
            "# LLVM-MCA-BEGIN multiply_region\nimul rcx, rdx\n# LLVM-MCA-END\n"
        )
        result = analyze_assembly(
            source,
            include=("instruction_info", "bottlenecks", "scheduler_stats"),
        )
        text_views = result["text_views"]
        self.assertEqual(text_views["format"], "llvm-mca-text")
        self.assertIn("18.", text_views["tool_version"])
        self.assertEqual([region["name"] for region in text_views["regions"]],
                         ["add_region", "multiply_region"])
        self.assertIn("bottlenecks", text_views["views"])

    def test_native_and_help_cpu_names_are_rejected_before_execution(self):
        for cpu in ("native", "help"):
            runner = _Runner(_payload())
            with self.assertRaisesRegex(ValueError, "invalid CPU"):
                analyze_assembly("nop", cpu=cpu, runner=runner)
            self.assertIsNone(runner.arguments)


if __name__ == "__main__":
    unittest.main()
