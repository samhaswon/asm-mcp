from pathlib import Path
from typing import Any, TypeAlias, TypedDict

PathLike: TypeAlias = str | Path
Record: TypeAlias = dict[str, Any]


class DatasetManifest(TypedDict):
    source: str
    source_name: str
    source_url: str
    version: str | None
    publication_date: str | None
    acquisition_date: str
    sha256: str
    license: str
    importer_version: str
    schema_version: int
    record_count: int


class SearchPage(TypedDict):
    results: list[Record]
    next_offset: int | None
    provenance: DatasetManifest
