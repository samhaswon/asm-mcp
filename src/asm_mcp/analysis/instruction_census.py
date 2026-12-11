"""Structured instruction counts for assembly and disassembly records."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

from asm_mcp.errors import ReferenceError as DataReferenceError

_REGISTER = re.compile(
    r"(?<![\w.$])%?(?P<name>[xyz]mm\d{1,2}|mm[0-7]|k[0-7]|st(?:\([0-7]\))?|"
    r"r(?:[0-9]{1,2}[bwd]?|[abcd]x|[sd]i|[sb]p)|e(?:[abcd]x|[sd]i|[sb]p)|"
    r"[abcd][hlx]|[sd]il?|[sb]pl?|[re]?ip)(?![\w.$])", re.I,
)
_MEMORY_SIZE = re.compile(
    r"\b(byte|word|dword|qword|tword|oword|xmmword|ymmword|zmmword)\s+ptr\b", re.I
)
_WIDTHS = {"byte": 8, "word": 16, "dword": 32, "qword": 64, "tword": 80,
           "oword": 128, "xmmword": 128, "ymmword": 256, "zmmword": 512}
_ATT_WIDTHS = {"b": 8, "w": 16, "l": 32, "q": 64}
_ATT_SIZED = frozenset({
    "adc", "add", "and", "cmp", "dec", "div", "idiv", "imul", "inc", "mov", "mul",
    "neg", "not", "or", "sbb", "sub", "test", "xchg", "xor",
})
_ATT_SUFFIXED = _ATT_SIZED.union({"call", "jmp", "lea", "pop", "push", "ret"})


def _register_kind(name: str) -> tuple[str, int | None]:
    register = name.lower().lstrip("%")
    if register.startswith("zmm"):
        return "vector", 512
    if register.startswith("ymm"):
        return "vector", 256
    if register.startswith("xmm"):
        return "vector", 128
    if register.startswith("mm"):
        return "vector", 64
    if register.startswith("k") and register[1:].isdigit():
        return "mask", 64
    if register.startswith("st"):
        return "x87", 80
    if register in {"rip", "eip", "ip"}:
        return "instruction_pointer", {"rip": 64, "eip": 32, "ip": 16}[register]
    if register.startswith("r") and register[1:2].isdigit():
        width = 8 if register.endswith("b") else 16 if register.endswith("w") else (
            32 if register.endswith("d") else 64
        )
        return "general_purpose", width
    if register.startswith("e"):
        return "general_purpose", 32
    if register in {"al", "ah", "bl", "bh", "cl", "ch", "dl", "dh", "sil", "dil", "bpl", "spl"}:
        return "general_purpose", 8
    if register in {"ax", "bx", "cx", "dx", "si", "di", "bp", "sp"}:
        return "general_purpose", 16
    if register in {"eax", "ebx", "ecx", "edx", "esi", "edi", "ebp", "esp"}:
        return "general_purpose", 32
    if register in {"rax", "rbx", "rcx", "rdx", "rsi", "rdi", "rbp", "rsp"}:
        return "general_purpose", 64
    return "unknown", None


def _split_operands(operands: str) -> list[str]:
    pieces = []
    nesting = 0
    start = 0
    for index, char in enumerate(operands):
        if char in "([{":
            nesting += 1
        elif char in ")]}":
            nesting -= 1
        elif char == "," and nesting == 0:
            pieces.append(operands[start:index].strip())
            start = index + 1
    if final := operands[start:].strip():
        pieces.append(final)
    return pieces


def _operand_shapes(
    operands: str, syntax: str, memory_width: int | None,
) -> list[dict[str, Any]]:
    pieces = _split_operands(operands)
    shapes = []
    for piece in pieces:
        lower = piece.lower()
        memory = ("[" in piece and "]" in piece) if syntax == "intel" else (
            "(" in piece and ")" in piece and not piece.startswith("%st(")
        )
        if memory:
            size_match = _MEMORY_SIZE.search(piece)
            width = _WIDTHS.get(size_match.group(1).lower()) if size_match else memory_width
            shapes.append({"kind": "memory", "width": width, "register_class": None})
            continue
        register_match = _REGISTER.search(piece)
        if register_match:
            register_class, width = _register_kind(register_match.group("name"))
            shapes.append({"kind": "register", "width": width,
                           "register_class": register_class})
            continue
        immediate = lower.startswith("$") or (
            syntax == "intel" and re.fullmatch(r"[-+]?(?:0x[0-9a-f]+|[0-9]+)", lower)
        )
        shapes.append({"kind": "immediate" if immediate else "unknown",
                       "width": None, "register_class": None})
    return shapes


def _reference_candidates(reference: Any, mnemonic: str) -> list[dict[str, Any]]:
    if reference is None:
        return []
    forms = []
    offset = 0
    try:
        for _ in range(4):
            pagination = {"offset": offset} if offset else {}
            result = reference.get_instruction(mnemonic, limit=100, **pagination)
            forms.extend(form for form in result.get("forms", []) if isinstance(form, Mapping))
            offset = result.get("next_offset")
            if offset is None:
                return forms
    except (AttributeError, KeyError, LookupError, ValueError):
        return []
    except DataReferenceError:
        return []
    return [*forms, {"_truncated": True}]


def _explicit_operands(form: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    operands = form.get("operands")
    if not isinstance(operands, list):
        return []
    return [
        item for item in operands
        if isinstance(item, Mapping) and item.get("source_attributes", {}).get("suppressed") != "1"
    ]


def _matches_shapes(form: Mapping[str, Any], shapes: list[dict[str, Any]],
                    encoding: str | None) -> bool:
    expected = _explicit_operands(form)
    if not isinstance(form.get("operands"), list) or len(expected) != len(shapes):
        return False
    if encoding and form.get("encoding_family") and encoding != form["encoding_family"]:
        return False
    for declared, actual in zip(expected, shapes, strict=True):
        kind = declared.get("kind")
        if (kind in {"register", "memory", "immediate"} and actual["kind"] != "unknown"
                and actual["kind"] != kind):
            return False
        width = declared.get("width")
        if width and actual["width"] and width != actual["width"]:
            return False
    return True


def _resolve_form(candidates: list[dict[str, Any]], shapes: list[dict[str, Any]],
                  encoding: str | None) -> tuple[dict[str, Any] | None, list[str], str]:
    if any(form.get("_truncated") for form in candidates):
        return None, ["additional_candidates"], "ambiguous"
    matches = [form for form in candidates if _matches_shapes(form, shapes, encoding)]
    if len(matches) == 1:
        return matches[0], [str(matches[0].get("id") or matches[0].get("xed_form"))], "matched"
    ids = [str(form.get("id") or form.get("xed_form") or "unknown") for form in matches]
    if matches:
        return None, ids, "ambiguous"
    return None, [], "unmatched" if candidates else "unavailable"


def _access(operand: Mapping[str, Any]) -> str:
    attrs = operand.get("source_attributes")
    if not isinstance(attrs, Mapping) or "r" not in attrs and "w" not in attrs:
        return "unknown"
    reads = str(attrs.get("r", "0")) == "1"
    writes = str(attrs.get("w", "0")) == "1"
    if reads and writes:
        return "read_write"
    if reads:
        return "read"
    if writes:
        return "write"
    return "none"


def instruction_census(
    source: Iterable[Any] | str,
    *,
    syntax: str = "intel",
    architecture: str = "x86_64",
    cpu: str = "x86-64",
    features: Iterable[str] = (),
    reference: Any = None,
    runner: Any = None,
) -> dict[str, Any]:
    """
    Count instructions and conservatively group decoded operand properties.

    :param source: Assembly text or structured decoded instruction records.
    :param syntax: Assembly syntax used when assembling text.
    :param architecture: Target architecture.
    :param cpu: Target CPU name.
    :param features: Explicit target features.
    :param reference: Optional reference database used to resolve unique forms.
    :param runner: Optional shared tool runner.
    :return: A JSON-compatible census with unknown and ambiguous states preserved.
    """
    if isinstance(source, str):
        from asm_mcp.toolchain.assembler import assemble

        assembled = assemble(source, syntax=syntax, architecture=architecture, cpu=cpu,
                             features=tuple(features), runner=runner)
        records = list(assembled["instructions"])
    else:
        records = list(source)
    mnemonics: Counter[str] = Counter()
    categories: Counter[str] = Counter()
    forms: Counter[str] = Counter()
    extensions: Counter[str] = Counter()
    operand_widths: Counter[str] = Counter()
    register_classes: Counter[str] = Counter()
    memory_access: Counter[str] = Counter()
    memory_operations: Counter[str] = Counter()
    byte_count = 0
    bytes_known = True
    normalized: list[dict[str, Any]] = []
    candidate_cache: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        if not isinstance(record, Mapping):
            raise ValueError("census inputs must be decoded instruction records")
        mnemonic = str(record.get("mnemonic") or record.get("opcode") or "").lower()
        if not mnemonic:
            mnemonic = "ambiguous"
        operands = str(record.get("operands", ""))
        raw_bytes = record.get("bytes")
        if raw_bytes is None and isinstance(record.get("encoding"), Mapping):
            raw_bytes = record["encoding"].get("bytes")
        if isinstance(raw_bytes, (bytes, bytearray, list, tuple)):
            byte_count += len(raw_bytes)
        elif isinstance(raw_bytes, str):
            byte_count += len(re.findall(r"[0-9a-fA-F]{2}", raw_bytes))
        elif isinstance(record.get("size"), int):
            byte_count += record["size"]
        else:
            bytes_known = False

        base = mnemonic[:-1] if syntax == "att" and mnemonic[-1:] in _ATT_WIDTHS else ""
        memory_width = _ATT_WIDTHS[mnemonic[-1]] if base in _ATT_SIZED else None
        shapes = _operand_shapes(operands, syntax, memory_width)
        if mnemonic not in candidate_cache:
            candidate_cache[mnemonic] = _reference_candidates(reference, mnemonic)
        candidates = candidate_cache[mnemonic]
        if not candidates and base in _ATT_SUFFIXED:
            if base not in candidate_cache:
                candidate_cache[base] = _reference_candidates(reference, base)
            candidates = candidate_cache[base]
        prefix = raw_bytes[:2].lower() if isinstance(raw_bytes, str) else None
        encoding = {"62": "EVEX", "c4": "VEX", "c5": "VEX"}.get(prefix)
        canonical_shapes = shapes if syntax == "intel" else list(reversed(shapes))
        form, candidate_ids, form_status = _resolve_form(
            candidates, canonical_shapes, encoding,
        )
        form_id = record.get("iform") or record.get("form")
        if form is not None:
            form_id = form.get("xed_form") or form.get("id")
        if form_id:
            forms[str(form_id)] += 1
        categories_for_record = record.get("categories") or (
            form.get("categories") if form else None
        ) or ([record["category"]] if record.get("category") else [])
        if isinstance(categories_for_record, str):
            categories_for_record = [categories_for_record]
        category = categories_for_record[0] if len(categories_for_record) == 1 else "ambiguous"
        categories[str(category)] += 1
        features_for_record = record.get("features") or (form.get("features") if form else [])
        if isinstance(features_for_record, list):
            extensions.update(str(item) for item in features_for_record)

        declared_operands = _explicit_operands(form) if form else []
        if syntax == "att":
            declared_operands.reverse()
        memory_shapes = []
        for index, shape in enumerate(shapes):
            width = shape["width"]
            if width:
                operand_widths[str(width)] += 1
            if shape["register_class"]:
                register_classes[shape["register_class"]] += 1
            if shape["kind"] == "memory":
                declared = declared_operands[index] if index < len(declared_operands) else {}
                access = _access(declared) if isinstance(declared, Mapping) else "unknown"
                memory_access[access] += 1
                memory_operations[access] += 1
                memory_shapes.append({"width": shape["width"], "access": access})
        mnemonics[mnemonic] += 1
        normalized.append({
            "mnemonic": mnemonic,
            "operands": operands,
            "operand_shapes": shapes,
            "form": form_id,
            "form_status": "known" if form_id else form_status,
            "form_candidates": candidate_ids,
            "isa_extensions": features_for_record if features_for_record else None,
            "isa_status": "known" if features_for_record else "unavailable",
            "category": category,
            "category_status": "known" if category != "ambiguous" else "ambiguous",
            "memory_operands": memory_shapes,
        })
    return {
        "instruction_count": sum(mnemonics.values()),
        "byte_count": byte_count if bytes_known else None,
        "byte_count_status": "known" if bytes_known else "incomplete",
        "mnemonic_counts": dict(sorted(mnemonics.items())),
        "category_counts": dict(sorted(categories.items())),
        "form_counts": dict(sorted(forms.items())),
        "isa_extension_counts": dict(sorted(extensions.items())),
        "operand_width_counts": dict(sorted(operand_widths.items())),
        "register_class_counts": dict(sorted(register_classes.items())),
        "memory_access_counts": dict(sorted(memory_access.items())),
        "memory_operation_counts": dict(sorted(memory_operations.items())),
        "ambiguous_category_count": categories.get("ambiguous", 0),
        "instructions": normalized,
    }
