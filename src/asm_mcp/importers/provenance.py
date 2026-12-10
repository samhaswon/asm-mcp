from datetime import date
from hashlib import sha256
from pathlib import Path
import re
from typing import BinaryIO
from xml.parsers import expat

from asm_mcp.errors import ReferenceError
from asm_mcp.models import DatasetManifest

SCHEMA_VERSION = 1
IMPORTER_VERSION = "0.1.0"

SOURCES = {
    "intel": (
        "Intel Intrinsics Guide",
        "https://www.intel.com/content/www/us/en/docs/intrinsics-guide/index.html",
        "Intel reference material. See the terms accompanying the acquired dataset.",
    ),
    "uops": (
        "uops.info",
        "https://uops.info/xml.html",
        "uops.info reference material. Redistribution permission has not been established.",
    ),
}


def snapshot(source: str, path: Path, destination: BinaryIO,
             expected_sha256: str | None) -> DatasetManifest:
    """
    Copy and validate the same bytes later consumed by the dataset importer.

    :param source: Dataset source key.
    :param path: Operator-supplied XML path.
    :param destination: Temporary binary file for the checked copy.
    :param expected_sha256: Optional expected SHA-256 in hexadecimal.
    :return: Initial dataset manifest.
    """
    if source not in SOURCES:
        raise ReferenceError(f"unknown dataset source {source!r}")
    if expected_sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
        raise ReferenceError("expected SHA-256 must contain 64 hexadecimal characters")

    def reject_doctype(*_args: object) -> None:
        raise ReferenceError("dataset XML must not contain a document type declaration")

    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = reject_doctype
    digest = sha256()
    try:
        with path.open("rb") as origin:
            for chunk in iter(lambda: origin.read(1024 * 1024), b""):
                parser.Parse(chunk, False)
                destination.write(chunk)
                digest.update(chunk)
        parser.Parse(b"", True)
    except (OSError, expat.ExpatError) as error:
        raise ReferenceError(f"cannot read {source} dataset {path}: {error}") from error

    checksum = digest.hexdigest()
    if expected_sha256 is not None and checksum != expected_sha256.lower():
        raise ReferenceError(f"SHA-256 mismatch for {source} dataset {path}")

    name, url, license_info = SOURCES[source]
    return {
        "source": source,
        "source_name": name,
        "source_url": url,
        "version": None,
        "publication_date": None,
        "acquisition_date": date.today().isoformat(),
        "sha256": checksum,
        "license": license_info,
        "importer_version": IMPORTER_VERSION,
        "schema_version": SCHEMA_VERSION,
        "record_count": 0,
    }
