"""Tests for constrained C and C++ compiler inputs."""

import unittest

from asm_mcp.errors import ToolchainError
from asm_mcp.toolchain.compiler import compile_source, _validate_options, _validate_source
from asm_mcp.toolchain.discovery import discover_tool


class CompilerValidationTests(unittest.TestCase):
    def test_accepts_self_contained_source_and_standard_include(self) -> None:
        _validate_source("#include <stdint.h>\nint value(void) { return 4; }\n")
        self.assertEqual(_validate_source("// note\r\nint value;\r"), "// note\nint value;\n")

    def test_checks_directives_after_normalizing_source(self) -> None:
        for source in (
            "// note\r#include HEADER\n",
            '#/* note\n */include "local.h"\n',
            '#include "local.h" <stdint.h>\n',
            '// note\r_Static_assert(1, "bad\rstring");',
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                _validate_source(source)

    def test_rejects_inline_assembly(self) -> None:
        for source in (
            'int f(void) { __asm__(".incbin \\\"/etc/passwd\\\""); }',
            'int f(void) { asm volatile ("nop"); }',
        ):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "inline assembly"):
                _validate_source(source)

    def test_rejects_path_includes(self) -> None:
        for source in ('#include "local.h"', '#include <../../etc/passwd>', '#include MACRO'):
            with self.subTest(source=source), self.assertRaises(ValueError):
                _validate_source(source)

    def test_rejects_preprocessor_escape_features(self) -> None:
        unsafe_sources = (
            "#pragma GCC poison asm",
            "#include_next <stdio.h>",
            "#import <stdio.h>",
            "#embed \"payload.bin\"",
            "#define JOIN(a, b) a ## b",
            "int x; \\\nint y;",
            "%:include <stdio.h>",
            "const char *s = \"??=\";",
            "int x = __has_include(<stdio.h>);",
        )
        for source in unsafe_sources:
            with self.subTest(source=source), self.assertRaises(ValueError):
                _validate_source(source)

    def test_ignores_asm_text_in_comments_and_literals(self) -> None:
        _validate_source('const char *text = "asm __asm__"; /* asm */ int f(void) { return 0; }')

    def test_accepts_digit_separators_and_character_literals(self) -> None:
        _validate_source("int f() { return 1'000 + 0xF'F + 'a'; }")
        with self.assertRaisesRegex(ValueError, "inline assembly"):
            _validate_source("int n = 1'000; asm(\"nop\");")

    def test_rejects_arbitrary_compiler_and_option_values(self) -> None:
        valid = ("c", None, "O2", "x86_64", "x86-64", (), "intel", ("object",))
        with self.assertRaises(ValueError):
            _validate_options("/tmp/compiler", *valid)
        with self.assertRaises(ValueError):
            unsafe = ("c", None, "O2", "x86_64", "x86-64", ("foo; -o /tmp/x",),
                      "intel", ("object",))
            _validate_options("gcc", *unsafe)
        with self.assertRaises(ValueError):
            unsupported = ("c", None, "O2", "x86_64", "x86-64", (), "intel", ("--",))
            _validate_options("gcc", *unsupported)

    def test_rejects_compiler_language_mismatch(self) -> None:
        with self.assertRaises(ValueError):
            _validate_options(
                "gcc", "c++", None, "O2", "x86_64", "x86-64", (), "intel", ("object",)
            )
        with self.assertRaises(ValueError):
            _validate_options(
                "gcc", "c", "c++17", "O2", "x86_64", "x86-64", (), "intel", ("object",)
            )
        with self.assertRaises(ValueError):
            compile_source("int x;", version=True)

    def test_maps_isa_names_to_backend_flag_spelling(self) -> None:
        flags = _validate_options(
            "gcc", "c", None, "O2", "x86_64", "x86-64", ("avx_vnni", "amx_tile"),
            "intel", ("object",),
        )
        self.assertEqual(flags, ("-mavxvnni", "-mamx-tile"))

    def test_gcc_compiles_c_assembly_and_object(self) -> None:
        try:
            discover_tool("gcc")
        except ToolchainError as error:
            self.skipTest(f"GCC is unavailable: {error}")
        result = compile_source(
            "int answer(void) { return 42; }",
            outputs=("assembly", "object", "disassembly"),
        )
        self.assertIn("answer", result["assembly"])
        self.assertTrue(result["object"].startswith(b"\x7fELF"))
        self.assertTrue(result["disassembly"]["instructions"])
        self.assertIn("gcc", result["tool"])

    def test_gxx_compiles_standard_header_and_feature(self) -> None:
        try:
            discover_tool("g++")
        except ToolchainError as error:
            self.skipTest(f"G++ is unavailable: {error}")
        result = compile_source(
            "#include <cstdint>\r\nuint64_t answer() { return 1'000; }\r",
            compiler="g++", standard="c++17", features=("avx2",),
            outputs=("object",),
        )
        self.assertTrue(result["object"].startswith(b"\x7fELF"))

    def test_compiles_with_an_exact_backend_version(self) -> None:
        try:
            discover_tool("gcc-12")
        except ToolchainError as error:
            self.skipTest(f"GCC 12 is unavailable: {error}")
        result = compile_source(
            "int answer(void) { return 42; }", version=12, outputs=("assembly",),
        )
        self.assertEqual(result["tool"], "gcc-12")
        self.assertIn("answer", result["assembly"])


if __name__ == "__main__":
    unittest.main()
