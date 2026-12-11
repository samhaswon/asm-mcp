from collections.abc import Iterator
from contextlib import closing, contextmanager
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import ParseError

from asm_mcp.errors import ReferenceError
from asm_mcp.importers import intel, uops
from asm_mcp.importers.provenance import snapshot
from asm_mcp.models import DatasetManifest, PathLike, Record

PARSERS = {"intel": intel.parse, "uops": uops.parse}


@contextmanager
def _dataset(source: str, path: PathLike, expected_sha256: str | None
             ) -> Iterator[tuple[DatasetManifest, Iterator[Record]]]:
    if source not in PARSERS:
        raise ReferenceError(f"unknown dataset source {source!r}")
    try:
        with TemporaryDirectory(prefix="asm-mcp-xml-") as directory:
            copy = Path(directory) / "dataset.xml"
            with copy.open("wb") as destination:
                manifest = snapshot(source, Path(path), destination, expected_sha256)
            metadata: dict[str, str] = {}

            def parsed() -> Iterator[Record]:
                yield from PARSERS[source](copy, metadata)
                manifest["version"] = metadata.get("version")
                manifest["publication_date"] = metadata.get("publication_date")

            with closing(parsed()) as records:
                yield manifest, records
    except (OSError, ParseError, ValueError) as error:
        raise ReferenceError(f"invalid {source} dataset {path}: {error}") from error


def _intrinsic_variant(record: Record) -> str:
    parameters = [parameter.get("type") for parameter in record["parameters"]]
    mappings = [(item["mnemonic"], item["xed_form"], item["form"])
                for item in record["mappings"]]
    identity = [record["name"], record["return_type"], parameters,
                sorted(record["features"]), record["technology"], mappings]
    return "intel:" + sha256(json.dumps(identity).encode()).hexdigest()[:24]


def _unique_records(records: Iterator[Record], key: str) -> Iterator[Record]:
    seen: set[str] = set()
    for record in records:
        identity: str = _intrinsic_variant(record) if key == "name" else record[key]
        if identity in seen:
            raise ReferenceError(f"duplicate dataset {key} {record[key]!r}")
        seen.add(identity)
        yield record
    if not seen:
        raise ReferenceError("dataset contains no supported records")


def validate_dataset(source: str, path: PathLike, *, sha256: str | None = None
                     ) -> DatasetManifest:
    """
    Validate local source XML and return its provenance manifest and record count.

    :param source: Dataset source key, either intel or uops.
    :param path: Path to the XML file.
    :param sha256: Optional expected checksum.
    :return: Dataset provenance manifest.
    """
    with _dataset(source, path, sha256) as (manifest, records):
        key = "name" if source == "intel" else "source_id"
        manifest["record_count"] = sum(1 for _ in _unique_records(records, key))
        return manifest


def _json(record: Record | DatasetManifest) -> str:
    return json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _filters(con: sqlite3.Connection, table: str, rowid: int,
             values: dict[str, list[str | int | None]]) -> None:
    con.executemany(
        f"INSERT OR IGNORE INTO {table} VALUES (?, ?, ?)",
        ((rowid, key, str(value).strip().casefold())
         for key, items in values.items() for value in items if value is not None and value != ""),
    )


def _index_intrinsic(con: sqlite3.Connection, record: Record) -> None:
    rowid = con.execute(
        "INSERT INTO intrinsics(name, variant_id, source, detail) VALUES (?, ?, 'intel', ?)",
        (record["name"], _intrinsic_variant(record), _json(record)),
    ).lastrowid
    con.executemany(
        "INSERT INTO mappings VALUES (?, ?, ?, ?)",
        ((rowid, position, item["mnemonic"], item["xed_form"])
         for position, item in enumerate(record["mappings"])),
    )
    parameters = record["parameters"]
    types = [param.get("type") for param in parameters]
    element_types = [
        name for param in parameters
        for name in (param.get("etype"), _element_type_alias(param.get("etype")))
    ]
    all_types = [*types, record["return_type"]]
    vector_widths = [
        width for width in (64, 128, 256, 512)
        if any(_is_vector_type(value, width) for value in all_types if value)
    ]
    _filters(con, "intrinsic_filters", rowid, {
        "feature": record["features"],
        "category": record["categories"],
        "input_type": types + element_types,
        "return_type": [record["return_type"]],
        "vector_width": vector_widths,
    })
    keywords = [
        *record["features"], *record["categories"], record["technology"] or "",
        *(item["mnemonic"] or "" for item in record["mappings"]),
        *(value for value in (*all_types, *element_types) if value),
    ]
    con.execute(
        "INSERT INTO intrinsic_search(rowid, name, description, keywords) VALUES (?, ?, ?, ?)",
        (rowid, record["name"], record["description"], " ".join(keywords)),
    )


def _is_vector_type(type_name: str, width: int) -> bool:
    type_name = type_name.strip().lstrip("_")
    words = type_name.split()
    return any(
        word.strip("*_").lower() in {f"m{width}{suffix}" for suffix in ("", "i", "d", "h", "bh")}
        for word in words
    )


def _element_type_alias(element_type: str | None) -> str | None:
    match = re.fullmatch(r"(si|ui|i|u|f|fp)([0-9]+)", (element_type or "").lower())
    if match is None:
        return None
    prefix, width = match.groups()
    if prefix.startswith("f"):
        return "float" + width
    return ("uint" if prefix.startswith("u") else "int") + width


def _index_form(con: sqlite3.Connection, record: Record) -> None:
    source_id: str = record["source_id"]
    architecture = "x86_64"
    identifier = f"{architecture}:uops:{sha256(source_id.encode()).hexdigest()[:24]}"
    measurements = record.pop("performance")
    rowid = con.execute(
        """INSERT INTO forms(id, source, source_id, architecture, mnemonic, xed_form, detail)
           VALUES (?, 'uops', ?, ?, ?, ?, ?)""",
        (identifier, source_id, architecture, record["mnemonic"], record["xed_form"],
         _json(record)),
    ).lastrowid
    for position, item in enumerate(measurements):
        cpu = item["microarchitecture"]
        con.execute("INSERT OR IGNORE INTO microarchitectures VALUES (?)", (cpu,))
        con.execute(
            "INSERT INTO measurements VALUES (?, ?, ?, ?, ?)",
            (rowid, position, cpu, item["kind"], _json(item)),
        )
    operands = record["operands"]
    _filters(con, "form_filters", rowid, {
        "feature": [*record["features"], record["source_attributes"].get("extension")],
        "category": record["categories"],
        "operand_type": [
            value for op in operands
            for value in (op["kind"], op.get("element_type"),
                          _element_type_alias(op.get("element_type")))
        ],
        "operand_width": [op["width"] for op in operands],
        "vector_width": [
            op.get("vector_width") for op in operands
        ],
        "memory_operand": [int(any(op["kind"] in ("memory", "mem") for op in operands))],
    })


def _index_instruction_search(con: sqlite3.Connection) -> None:
    rows = con.execute(
        """SELECT f.rowid, f.mnemonic, f.detail,
                  (SELECT group_concat(json_extract(i.detail, '$.description'), ' ')
                   FROM mappings m JOIN intrinsics i ON i.rowid = m.intrinsic
                   WHERE m.xed_form = f.xed_form
                     AND (m.mnemonic = f.mnemonic OR m.mnemonic = ''))
           FROM forms f ORDER BY f.rowid"""
    )
    for rowid, mnemonic, detail, linked_descriptions in rows:
        record = json.loads(detail)
        description = " ".join(filter(None, (record["description"], linked_descriptions)))
        keywords = " ".join(filter(None, (
            record["source_id"], record["xed_form"], record["encoding"],
            record.get("encoding_family"),
            *record["features"], *record["categories"],
            *(operand["kind"] for operand in record["operands"]),
        )))
        con.execute(
            """INSERT INTO instruction_search(rowid, name, description, keywords)
               VALUES (?, ?, ?, ?)""",
            (rowid, mnemonic, description, keywords),
        )


def _import(con: sqlite3.Connection, source: str, path: PathLike,
            checksum: str | None) -> DatasetManifest:
    with _dataset(source, path, checksum) as (manifest, records):
        con.execute("INSERT INTO datasets VALUES (?, '{}')", (source,))
        key, index = ("name", _index_intrinsic) if source == "intel" else ("source_id", _index_form)
        count = 0
        for record in _unique_records(records, key):
            index(con, record)
            count += 1
        manifest["record_count"] = count
        con.execute("UPDATE datasets SET manifest = ? WHERE source = ?", (_json(manifest), source))
        return manifest


def build_database(path: PathLike, *, intel: PathLike | None = None, uops: PathLike | None = None,
                   intel_sha256: str | None = None, uops_sha256: str | None = None
                   ) -> list[DatasetManifest]:
    """
    Build and atomically publish a SQLite snapshot using the supplied local datasets.

    :param path: Destination database path.
    :param intel: Optional Intel Intrinsics Guide XML file.
    :param uops: Optional uops.info XML file.
    :param intel_sha256: Optional expected Intel checksum.
    :param uops_sha256: Optional expected uops.info checksum.
    :return: Installed dataset manifests, ordered by source key.
    """
    destination = Path(path).absolute()
    sources = [("intel", intel, intel_sha256), ("uops", uops, uops_sha256)]
    if not any(origin is not None for _, origin, _ in sources):
        raise ReferenceError("supply at least one local dataset")
    manifests: list[DatasetManifest] = []
    try:
        for source, origin, checksum in sources:
            if origin is None and checksum is not None:
                raise ReferenceError(f"cannot verify a checksum without the {source} dataset")
            if origin is not None and Path(origin).resolve() == destination.resolve():
                raise ReferenceError("database destination must differ from its input files")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".asm-mcp-build-", dir=destination.parent) as directory:
            staging = Path(directory) / "reference.sqlite3"
            with closing(sqlite3.connect(staging)) as con, con:
                con.execute("PRAGMA foreign_keys = ON")
                con.executescript(files("asm_mcp.reference").joinpath("schema.sql").read_text())
                for source, origin, checksum in sources:
                    if origin is not None:
                        manifests.append(_import(con, source, origin, checksum))
                _index_instruction_search(con)
                con.execute(
                    "INSERT INTO intrinsic_search(intrinsic_search) VALUES ('integrity-check')"
                )
                con.execute(
                    "INSERT INTO instruction_search(instruction_search) VALUES ('integrity-check')"
                )
                if con.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise ReferenceError("reference database failed SQLite integrity checks")
                if con.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise ReferenceError("reference database failed SQLite foreign-key checks")
            staging.replace(destination)
    except (OSError, sqlite3.Error) as error:
        raise ReferenceError(f"cannot build reference database {destination}: {error}") from error
    return manifests
