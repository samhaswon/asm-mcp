"""Importer for locally acquired uops.info XML snapshots."""

from __future__ import annotations

from collections.abc import Iterator
import hashlib
import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET
from typing import Any


_FLOAT = re.compile(r"^-?\d+(?:\.\d+)?$")
_PORT_GROUP = re.compile(r"(\d+)\*((?:FP|P|p)[0-9A-F]+|[A-Z][A-Z0-9_]*)")
_NUMBERED_PORTS = re.compile(r"(FP|P|p)([0-9A-F]+)")
_VECTOR_REGISTER = re.compile(r"\b(?:XMM|YMM|ZMM|MM)\d+\b", re.IGNORECASE)


def _ports(value: str | None) -> list[dict[str, Any]] | None:
    if not value:
        return None
    groups = []
    for part in value.split("+"):
        match = _PORT_GROUP.fullmatch(part)
        if match is None:
            return None
        count, label = match.groups()
        numbered = _NUMBERED_PORTS.fullmatch(label)
        if numbered:
            prefix, port_ids = numbered.groups()
            ports = [f"{prefix}{port}" for port in port_ids]
        else:
            ports = [label]
        groups.append({"count": int(count), "ports": ports})
    return groups


def _number(value: str | None) -> float | int | None:
    if value is None or not _FLOAT.fullmatch(value):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return int(value) if "." not in value else number


def _measurement(element: ET.Element, architecture: str, kind: str) -> dict[str, Any]:
    metrics: dict[str, Any] = {
        key: _number(value) if key != "ports" else value
        for key, value in element.attrib.items()
    }
    latencies = []
    for latency in element.findall("latency"):
        source_attributes = dict(latency.attrib)
        record: dict[str, Any] = dict(source_attributes)
        for key in ("start_op", "target_op"):
            record[key] = _number(record.get(key))
        for key, value in tuple(record.items()):
            if key.endswith("_is_upper_bound"):
                record[key] = value == "1"
            elif key.startswith("cycles"):
                record[key] = _number(value)
        record["source_attributes"] = source_attributes
        latencies.append(record)
    metrics["latencies"] = latencies
    metrics.setdefault("ports", None)
    metrics.setdefault("uops", None)
    metrics["latency"] = _number(element.get("latency"))
    throughput_method = next(
        (key for key in ("TP_loop", "TP", "TP_unrolled") if metrics.get(key) is not None), None,
    )
    metrics["throughput"] = metrics[throughput_method] if throughput_method is not None else None
    metrics["throughput_method"] = throughput_method
    metrics["port_usage"] = _ports(element.get("ports"))
    metrics["units"] = {
        "latency": "cycles",
        "throughput": "cycles_per_instruction",
        "uops": "micro_ops",
    }
    return {
        "microarchitecture": architecture,
        "kind": kind,
        "metrics": metrics,
        "source_attributes": dict(element.attrib),
    }


def _instruction(element: ET.Element) -> dict[str, Any]:
    attrs = dict(element.attrib)
    template = attrs.get("asm", "")
    # Keep semantic prefixes such as LOCK, while removing encoding preferences.
    mnemonic = re.sub(r"^(?:(?:\{[^{}]+\}|REX64|data16)\s+)+", "", template.strip())
    mnemonic = mnemonic or attrs.get("iclass")
    form = attrs.get("iform")
    if not mnemonic or not form:
        raise ValueError("uops.info instruction is missing asm or iform")

    operands = []
    for operand in element.findall("operand"):
        operand_attrs = dict(operand.attrib)
        kind = {
            "reg": "register",
            "mem": "memory",
            "imm": "immediate",
        }.get(operand_attrs.get("type", ""), operand_attrs.get("type", "unknown"))
        register_text = (operand.text or "").strip()
        is_vector = bool(_VECTOR_REGISTER.search(register_text))
        if kind == "memory" and operand_attrs.get("memory-prefix", "").lower().startswith(
            ("xmm", "ymm", "zmm")
        ):
            is_vector = True
        operands.append({
            "kind": kind,
            "width": _number(operand_attrs.get("width")),
            "element_type": operand_attrs.get("xtype"),
            "vector_width": _number(operand_attrs.get("width")) if is_vector else None,
            "source_attributes": operand_attrs,
            "registers": register_text or None,
        })

    performance = []
    for architecture in element.findall("architecture"):
        arch_name = architecture.get("name")
        if not arch_name:
            raise ValueError(f"uops.info architecture for {form} has no name")
        for child in architecture:
            if child.tag == "measurement":
                performance.append(_measurement(child, arch_name, "measured"))
            elif child.tag == "IACA":
                performance.append(_measurement(child, arch_name, "modeled"))

    identity = "\0".join((
        attrs.get("extension", ""), form, attrs.get("opcode", ""),
        attrs.get("string", ""),
    ))
    source_id = ":".join((
        attrs.get("extension", ""), form, attrs.get("opcode", ""),
        hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16],
    ))
    return {
        "mnemonic": mnemonic,
        "source_id": source_id,
        "xed_form": form,
        "encoding": attrs.get("opcode"),
        "encoding_family": (
            "EVEX" if attrs.get("evex") == "1" else
            "VEX" if attrs.get("vex") == "1" else None
        ),
        "masking": attrs.get("mask"),
        "zeroing": attrs.get("zeroing") == "1" if "zeroing" in attrs else None,
        "description": attrs.get("summary"),
        "features": [attrs["isa-set"]] if attrs.get("isa-set") else [],
        "categories": [attrs["category"]] if attrs.get("category") else [],
        "operands": operands,
        "performance": performance,
        "source_attributes": attrs,
    }


def parse(path: Path, metadata: dict[str, str]) -> Iterator[dict[str, Any]]:
    """
    Yield normalized instruction forms from a uops.info XML file.

    :param path: Validated local XML snapshot.
    :param metadata: Mutable metadata populated from the XML root attributes.
    :return: An iterator over the instruction records.
    """
    with path.open("rb") as source:
        events = ET.iterparse(source, events=("start", "end"))
        _, root = next(events)
        if root.tag != "root":
            raise ValueError("uops.info XML root element must be <root>")
        if "date" in root.attrib:
            metadata["publication_date"] = root.attrib["date"]
            metadata["version"] = root.attrib["date"]
        if "version" in root.attrib:
            metadata["version"] = root.attrib["version"]

        parents = [root]
        for event, element in events:
            if event == "start":
                parents.append(element)
                continue
            parents.pop()
            if element.tag == "instruction":
                record = _instruction(element)
                if parents:
                    parents[-1].remove(element)
                yield record
