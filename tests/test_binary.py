"""Tests for binary disassembly and object input validation."""

import unittest

from asm_mcp.toolchain.disassembler import (
    _raw_elf,
    decode_instruction,
    disassemble_raw,
    parse_disassembly,
)
from asm_mcp.toolchain.object_inspection import _validate


class BinaryTests(unittest.TestCase):
    def test_parse_disassembly_rows(self) -> None:
        rows = parse_disassembly(
            "  0:  48 89 e5  movq %rsp, %rbp\n  3:  c3  retq\n"
            "  4:  31 c0\txor\teax, eax"
        )
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["offset"], 0)
        self.assertEqual(rows[0]["bytes"], "4889e5")
        self.assertEqual(rows[0]["mnemonic"], "movq")
        self.assertEqual(rows[2]["mnemonic"], "xor")
        self.assertEqual(rows[2]["operands"], "eax, eax")

    def test_raw_input_bounds_and_syntax(self) -> None:
        with self.assertRaises(ValueError):
            disassemble_raw(b"\x90", syntax="invalid")
        with self.assertRaises(ValueError):
            disassemble_raw(b"\x90", offset=-1)
        with self.assertRaises(ValueError):
            disassemble_raw(b"x" * (4 * 1024 * 1024 + 1))

    def test_raw_disassembly_preserves_original_bytes_and_offsets(self) -> None:
        code = bytes.fromhex("2e 66 90 e8 00 00 00 00 0f")
        self.assertEqual(_raw_elf(code)[64:64 + len(code)], code)
        result = disassemble_raw(code, offset=0x400)
        instructions = result["instructions"]
        self.assertEqual("".join(str(item["bytes"]) for item in instructions), code.hex())
        self.assertEqual(instructions[0]["bytes"], "2e6690")
        self.assertEqual(instructions[1]["bytes"], "e800000000")
        self.assertEqual(instructions[2]["bytes"], "0f")
        self.assertEqual(instructions[0]["offset"], 0x400)
        self.assertEqual(instructions[1]["offset"], 0x403)
        self.assertEqual(instructions[2]["offset"], 0x408)
        self.assertEqual(instructions[2]["mnemonic"], "<unknown>")
        self.assertTrue(result["diagnostics"])

    def test_zero_bytes_and_single_instruction_decoding(self) -> None:
        code = b"\0" * 32
        records = disassemble_raw(code)["instructions"]
        self.assertEqual("".join(item["bytes"] for item in records), code.hex())
        self.assertEqual(decode_instruction(b"\x90", offset=20)["offset"], 20)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            decode_instruction(b"\x90\xc3")

    def test_reject_non_elf_and_wrong_architecture(self) -> None:
        with self.assertRaises(ValueError):
            _validate(b"not elf")
        image = bytearray(64)
        image[:6] = b"\x7fELF\x02\x01"
        image[18:20] = (183).to_bytes(2, "little")
        with self.assertRaises(ValueError):
            _validate(bytes(image))


if __name__ == "__main__":
    unittest.main()
