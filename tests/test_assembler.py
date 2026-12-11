import unittest

from asm_mcp.analysis.llvm_mca import analyze_assembly
from asm_mcp.toolchain.assembler import assemble, encode_instruction, validate_assembly


class AssemblyValidationTests(unittest.TestCase):
    def test_accepts_instructions_labels_and_safe_directives(self):
        source = ".text\n.globl f\nf:\n  xor eax, eax # clear result\n  ret\n"
        self.assertEqual(validate_assembly(source), source)

    def test_rejects_file_access_directives(self):
        for directive in (".include \"input.s\"", ".incbin \"secret\""):
            with self.subTest(directive=directive):
                with self.assertRaisesRegex(ValueError, "unsupported assembler directive"):
                    validate_assembly(directive)

    def test_rejects_directive_after_label(self):
        with self.assertRaisesRegex(ValueError, "unsupported assembler directive"):
            validate_assembly('entry: .incbin "data"')

    def test_rejects_later_directive_after_statement_separator(self):
        for source in (".text; .incbin \"data\"", '.text; .include "input.s"'):
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, "unsupported assembler directive"):
                    validate_assembly(source)

    def test_rejects_block_comments_before_tool_invocation(self):
        for consumer in (assemble, analyze_assembly):
            with self.subTest(consumer=consumer):
                with self.assertRaisesRegex(ValueError, "block comment"):
                    consumer("/* comment */ nop")
        self.assertEqual(validate_assembly('.ascii "/*"'), '.ascii "/*"')

    def test_rejects_unsafe_section_forms(self):
        for source in ('.section .text; .incbin "x"', '.section .text, "w", @progbits'):
            with self.subTest(source=source):
                with self.assertRaises(ValueError):
                    validate_assembly(source)

    def test_accepts_local_labels_and_references(self):
        source = ".Lloop:\n  dec ecx\n  jne .Lloop\n"
        self.assertEqual(validate_assembly(source), source)

    def test_rejects_oversized_input_and_invalid_syntax(self):
        with self.assertRaisesRegex(ValueError, "exceeds"):
            validate_assembly("nop\n" * 20_000)
        with self.assertRaisesRegex(ValueError, "syntax"):
            validate_assembly("nop", syntax="unknown")

    def test_assemble_rejects_invalid_arguments_before_runner(self):
        with self.assertRaisesRegex(ValueError, "syntax"):
            assemble("nop", syntax="unknown")
        with self.assertRaisesRegex(ValueError, "x86_64"):
            assemble("nop", architecture="native")
        with self.assertRaisesRegex(ValueError, "CPU"):
            assemble("nop", cpu="native")


class AssemblyIntegrationTests(unittest.TestCase):
    def test_encode_instruction_returns_machine_code(self):
        self.assertEqual(encode_instruction("nop"), b"\x90")
        self.assertEqual(
            encode_instruction("crc32 eax, ebx", cpu="skylake"), bytes.fromhex("f20f38f1c3"),
        )
        with self.assertRaises(ValueError):
            encode_instruction('call external_symbol')
        with self.assertRaises(ValueError):
            encode_instruction(".byte 0x90")

    def test_unknown_backend_cpu_and_features_are_errors(self):
        for options in ({"cpu": "asm-mcp-nonexistent-cpu"},
                        {"features": ("asm-mcp-nonexistent-feature",)}):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, "recognized"):
                assemble("nop", **options)


if __name__ == "__main__":
    unittest.main()
