import unittest

from asm_mcp.analysis import compare_assembly, compare_compilers, instruction_census


class InstructionCensusTests(unittest.TestCase):
    def test_structured_counts_and_missing_bytes(self):
        result = instruction_census([
            {"mnemonic": "add", "operands": "eax, ebx", "size": 2},
            {"mnemonic": "vfoo", "operands": "xmm0, xmm1"},
        ])

        self.assertEqual(result["instruction_count"], 2)
        self.assertIsNone(result["byte_count"])
        self.assertEqual(result["byte_count_status"], "incomplete")
        self.assertEqual(result["category_counts"]["ambiguous"], 2)
        self.assertEqual(result["ambiguous_category_count"], 2)
        self.assertEqual(result["register_class_counts"], {"general_purpose": 2, "vector": 2})
        self.assertEqual(result["operand_width_counts"], {"128": 2, "32": 2})

    def test_att_address_commas_do_not_split_memory_operands(self):
        result = instruction_census([
            {"mnemonic": "movl", "operands": "4(%rax,%rcx,2), %edx", "bytes": "8b544804"},
        ], syntax="att")
        self.assertEqual(len(result["instructions"][0]["operand_shapes"]), 2)
        self.assertEqual(result["memory_access_counts"], {"unknown": 1})

    def test_operand_groups_and_unique_reference_resolution(self):
        class Reference:
            def get_instruction(self, mnemonic, *, limit):
                return {"forms": [{
                    "id": "mov-form",
                    "xed_form": "MOV_GPRv_MEMv",
                    "mnemonic": mnemonic,
                    "operands": [
                        {"kind": "register", "width": 32, "source_attributes": {}},
                        {"kind": "memory", "width": 32,
                         "source_attributes": {"r": "1"}},
                    ],
                    "categories": ["DATAXFER"],
                    "features": ["BASE"],
                }]}

        result = instruction_census([
            {"mnemonic": "mov", "operands": "eax, dword ptr [rbx]", "bytes": "8b03"}
        ], reference=Reference())

        instruction = result["instructions"][0]
        self.assertEqual(instruction["form_status"], "known")
        self.assertEqual(instruction["category"], "DATAXFER")
        self.assertEqual(instruction["isa_extensions"], ["BASE"])
        self.assertEqual(instruction["memory_operands"], [{"width": 32, "access": "read"}])
        self.assertEqual(result["operand_width_counts"], {"32": 2})
        self.assertEqual(result["register_class_counts"], {"general_purpose": 1})
        self.assertEqual(result["memory_operation_counts"], {"read": 1})

    def test_unavailable_or_ambiguous_reference_stays_unknown(self):
        class Reference:
            def get_instruction(self, mnemonic, *, limit):
                return {"forms": [
                    {"id": "one", "operands": [{"kind": "register", "width": 32}]},
                    {"id": "two", "operands": [{"kind": "register", "width": 32}]},
                ]}

        result = instruction_census([
            {"mnemonic": "mystery", "operands": "eax"},
            {"mnemonic": "unknown", "operands": "dword ptr [rax]"},
        ], reference=Reference())

        self.assertEqual(result["instructions"][0]["form_status"], "ambiguous")
        self.assertEqual(result["instructions"][0]["category"], "ambiguous")
        self.assertEqual(result["instructions"][1]["form_status"], "unmatched")
        self.assertEqual(result["memory_access_counts"], {"unknown": 1})

    def test_form_resolution_considers_later_reference_pages(self):
        class Reference:
            def get_instruction(self, mnemonic, *, limit, offset=0):
                if offset == 0:
                    return {"forms": [{"operands": []}] * limit, "next_offset": limit}
                return {"forms": [{"id": "second-page", "operands": [{"kind": "register"}]}]}

        result = instruction_census(
            [{"mnemonic": "bswap", "operands": "eax", "bytes": "0fc8"}],
            reference=Reference(),
        )
        self.assertEqual(result["form_counts"], {"second-page": 1})

    def test_assembly_text_counts_bytes_when_present(self):
        result = instruction_census("add rax, rbx\nret")

        self.assertEqual(result["instruction_count"], 2)
        self.assertGreater(result["byte_count"], 0)
        self.assertEqual(result["byte_count_status"], "known")


class ComparisonTests(unittest.TestCase):
    def test_counts_and_selection_differences(self):
        result = compare_assembly("add eax, ebx\nret", "lea eax, [eax+ebx]\nret")

        self.assertEqual(result["instruction_count_delta"], 0)
        self.assertIsInstance(result["byte_count_delta"], int)
        self.assertEqual(len(result["selection_differences"]), 2)

    def test_optional_mca_hook(self):
        result = compare_assembly("ret", "ret", mca_runner=lambda code: {"input": code})

        self.assertEqual(result["mca"]["before"]["input"], "ret")
        self.assertEqual(result["mca"]["after"]["input"], "ret")

    def test_compiler_output_comparison(self):
        result = compare_compilers("int f(void) { return 1; }", [
            {"name": "clang", "compiler": "clang", "language": "c", "optimization": "O2"},
            {"name": "gcc", "compiler": "gcc", "language": "c", "optimization": "O2"},
        ])

        self.assertEqual(len(result["configurations"]), 2)
        self.assertEqual(len(result["comparisons"]), 1)

    def test_mca_comparison_preserves_labeled_branch_instructions(self):
        source = "xor eax, eax\n.Lloop: add eax, 1\ncmp eax, 5\njne .Lloop"
        result = compare_assembly(source, "xor eax, eax\nnop", analyze_cpu="skylake")
        region = result["mca"]["before"]["regions"][0]
        self.assertEqual(region["instruction_count"], 4)
        self.assertEqual(region["instruction_census"]["jne"], 1)


if __name__ == "__main__":
    unittest.main()
