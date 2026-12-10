"""Importer for Intel Intrinsics Guide XML snapshots."""

from __future__ import annotations

from collections.abc import Iterator
import math
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET


def _text(element: ET.Element | None) -> str | None:
    if element is None:
        return None
    value = "".join(element.itertext()).strip()
    return value or None


def _children_text(element: ET.Element, tag: str) -> list[str]:
    return [value for child in element.findall(tag) if (value := _text(child))]


def _metadata(element: ET.Element) -> dict[str, Any]:
    result: dict[str, Any] = dict(element.attrib)
    value = _text(element)
    if value is not None:
        result["text"] = value
    return result


def _number(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except ValueError:
        return None


def _performance(intrinsic: ET.Element) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for perf in intrinsic.findall("perf") + intrinsic.findall("performance"):
        architecture = perf.find("architecture")
        item: dict[str, Any] = {
            "microarchitecture": (
                architecture.get("name", "") if architecture is not None else ""
            ),
            "kind": perf.get("kind", "unspecified"),
            "attributes": dict(perf.attrib),
            "architecture": dict(architecture.attrib) if architecture is not None else None,
            "latency": _number(architecture.get("latency")) if architecture is not None else None,
            "throughput": (
                _number(architecture.get("throughput")) if architecture is not None else None
            ),
            "units": {"latency": "cycles", "throughput": "cycles_per_instruction"},
        }
        item["metrics"] = [
            _metadata(node) for node in perf if node.tag != "architecture"
        ]
        entries.append(item)
    return entries


def parse(path: Path, metadata: dict[str, str]) -> Iterator[dict[str, Any]]:
    """Yield normalized intrinsic records from an Intel Guide XML snapshot.

    :param path: Path to the validated local XML snapshot.
    :param metadata: Dataset metadata updated with XML version and publication date.
    :raises ValueError: If the document root or an intrinsic identity is invalid.
    """
    root = ET.parse(path).getroot()
    if root.tag not in {"intrinsics", "intrinsics_list", "IntelIntrinsicsGuide"}:
        raise ValueError(f"Unexpected Intel Intrinsics Guide root element: {root.tag}")

    if root.get("version"):
        metadata["version"] = root.attrib["version"]
    for date_key in ("date", "publication_date", "published"):
        if root.get(date_key):
            metadata["publication_date"] = root.attrib[date_key]
            break

    for intrinsic_index, intrinsic in enumerate(root.findall("intrinsic")):
        name = intrinsic.get("name")
        if not name:
            raise ValueError(f"Intel intrinsic at index {intrinsic_index} has no name")

        return_element = intrinsic.find("return")
        return_type = (
            return_element.get("type")
            if return_element is not None
            else intrinsic.get("rettype")
        )
        parameters = [dict(parameter.attrib) for parameter in intrinsic.findall("parameter")]
        mappings = [
            {
                "mnemonic": instruction.get("name", ""),
                "xed_form": (
                    instruction.get("xed")
                    or instruction.get("iform")
                    or instruction.get("xed_iform")
                ),
                "form": instruction.get("form"),
                "source_metadata": dict(instruction.attrib),
            }
            for instruction in intrinsic.findall("instruction")
        ]
        features = [
            value
            for node in intrinsic.findall("CPUID")
            if (value := _text(node))
        ]
        if not features:
            feature_text = intrinsic.get("CPUID") or intrinsic.get("cpuid") or ""
            features = [part.strip() for part in feature_text.split(",") if part.strip()]
        categories = _children_text(intrinsic, "category")
        if intrinsic.get("category"):
            categories.insert(0, intrinsic.attrib["category"])
        operation = _text(intrinsic.find("operation"))
        headers = _children_text(intrinsic, "header")
        if not headers and intrinsic.get("header"):
            headers = [intrinsic.attrib["header"]]
        is_sequence = intrinsic.get("sequence", "").upper() == "TRUE"

        record: dict[str, Any] = {
            "name": name,
            "description": _text(intrinsic.find("description")),
            "features": features,
            "categories": categories,
            "technology": intrinsic.get("tech"),
            "mappings": mappings,
            "parameters": parameters,
            "return_type": return_type,
            "operation": operation,
            "header": headers[0] if headers else None,
            "headers": headers,
            "sequence": is_sequence,
            "instruction_sequence": (
                [item["mnemonic"] for item in mappings] if is_sequence else None
            ),
            "performance": _performance(intrinsic),
            "source_metadata": {
                "attributes": dict(intrinsic.attrib),
                "return": dict(return_element.attrib) if return_element is not None else None,
            },
        }
        yield record
