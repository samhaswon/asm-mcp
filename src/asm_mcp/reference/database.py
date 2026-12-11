from collections.abc import Sequence
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
from types import TracebackType

from asm_mcp.errors import ReferenceError
from asm_mcp.importers.provenance import SCHEMA_VERSION
from asm_mcp.models import DatasetManifest, PathLike, Record, SearchPage

_MAX_LIMIT = 100
_MAX_OFFSET = 1_000_000
_CPU_ALIASES = {
    "CON": ("conroe",),
    "WOL": ("wolfdale",),
    "BNL": ("bonnell",),
    "AMT": ("airmont",),
    "GLM": ("goldmont",),
    "GLP": ("goldmont-plus",),
    "TRM": ("tremont",),
    "NHM": ("nehalem",),
    "WSM": ("westmere",),
    "SNB": ("sandybridge", "sandy-bridge"),
    "IVB": ("ivybridge", "ivy-bridge"),
    "HSW": ("haswell",),
    "BDW": ("broadwell",),
    "SKL": ("skylake",),
    "SKX": ("skylake-avx512", "skylake-x"),
    "KBL": ("kabylake", "kaby-lake"),
    "CFL": ("coffeelake", "coffee-lake"),
    "CNL": ("cannonlake", "cannon-lake"),
    "CLX": ("cascadelake", "cascade-lake"),
    "ICL": ("icelake-client", "ice-lake-client"),
    "TGL": ("tigerlake", "tiger-lake"),
    "RKL": ("rocketlake", "rocket-lake"),
    "SPR": ("sapphirerapids", "sapphire-rapids"),
    "ADL-P": ("alderlake-p", "golden-cove"),
    "ADL-E": ("alderlake-e", "gracemont"),
    "EMR": ("emeraldrapids", "emerald-rapids"),
    "MTL-P": ("meteorlake-p", "redwood-cove"),
    "MTL-E": ("meteorlake-e", "crestmont"),
    "ARL-P": ("arrowlake-p", "lion-cove"),
    "ARL-E": ("arrowlake-e", "skymont"),
    "ZEN+": ("zen+", "zenplus"),
    "ZEN2": ("zen-2", "znver2"),
    "ZEN3": ("zen-3", "znver3"),
    "ZEN4": ("zen-4", "znver4"),
    "ZEN5": ("zen-5", "znver5"),
}
_STOP_WORDS = frozenset({"a", "an", "and", "by", "for", "from", "of", "the", "to", "with"})
_SearchValue = str | int | None


def _page(limit: int, offset: int) -> None:
    if type(limit) is not int or not 1 <= limit <= _MAX_LIMIT:
        raise ReferenceError(f"limit must be an integer between 1 and {_MAX_LIMIT}")
    if type(offset) is not int or not 0 <= offset <= _MAX_OFFSET:
        raise ReferenceError(f"offset must be an integer between 0 and {_MAX_OFFSET}")


def _next_offset(size: int, limit: int, offset: int) -> int | None:
    return offset + limit if size > limit and offset + limit <= _MAX_OFFSET else None


def _summary(text: str | None) -> str | None:
    if text is None:
        return None
    condensed = " ".join(text.split())
    return condensed if len(condensed) <= 240 else condensed[:237] + "..."


class ReferenceDatabase:
    """
    Query one versioned, read-only SQLite reference snapshot.

    :param path: Path to a database created by :func:`build_database`.
    """

    def __init__(self, path: PathLike):
        uri = Path(path).absolute().as_uri() + "?mode=ro&immutable=1"
        try:
            self._con = sqlite3.connect(uri, uri=True)
            self._con.row_factory = sqlite3.Row
            self._con.execute("PRAGMA query_only = ON")
            version = self._con.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise ReferenceError(
                    f"unsupported schema version {version}, expected {SCHEMA_VERSION}"
                )
            self._manifests: dict[str, DatasetManifest] = {
                row["source"]: json.loads(row["manifest"])
                for row in self._con.execute("SELECT * FROM datasets ORDER BY source")
            }
        except (ReferenceError, sqlite3.Error, ValueError) as error:
            if hasattr(self, "_con"):
                self._con.close()
            raise ReferenceError(f"cannot open reference database {path}: {error}") from error

    def __enter__(self) -> "ReferenceDatabase":
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 traceback: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        """Close the SQLite connection."""
        self._con.close()

    def _query(self, sql: str, parameters: Sequence[object] = ()) -> list[sqlite3.Row]:
        try:
            with closing(self._con.execute(sql, parameters)) as cursor:
                return cursor.fetchall()
        except sqlite3.Error as error:
            raise ReferenceError(f"reference query failed: {error}") from error

    def _require_source(self, source: str) -> DatasetManifest:
        try:
            return self._manifests[source].copy()
        except KeyError:
            raise ReferenceError(f"{source} dataset is unavailable in this snapshot") from None

    def dataset_info(self) -> list[DatasetManifest]:
        """
        Return the provenance manifests for the installed datasets.

        :return: Installed manifests ordered by source key.
        """
        return [manifest.copy() for manifest in self._manifests.values()]

    def get_intrinsic(self, name: str) -> Record:
        """
        Look up an intrinsic and resolve its instruction mappings by exact XED form.

        :param name: Full intrinsic name.
        :return: Intrinsic details, mapping status, and provenance.
        """
        manifest = self._require_source("intel")
        rows = self._query(
            """SELECT detail, variant_id FROM intrinsics WHERE name = ? OR variant_id = ?
               ORDER BY variant_id""",
            (name, name),
        )
        if not rows:
            raise ReferenceError(f"unknown intrinsic {name!r}")
        variants = [self._intrinsic_detail(row) for row in rows]
        if len(variants) == 1:
            return {**variants[0], "provenance": manifest}
        return {"name": variants[0]["name"], "variants": variants, "provenance": manifest}

    def _intrinsic_detail(self, row: sqlite3.Row) -> Record:
        record = json.loads(row["detail"])
        record["id"] = row["variant_id"]
        for item in record["mappings"]:
            candidates = []
            if item["xed_form"]:
                candidates = self._query(
                    """SELECT id FROM forms WHERE xed_form = ? AND (? = '' OR mnemonic = ?)
                       ORDER BY id""",
                    (item["xed_form"], item["mnemonic"], item["mnemonic"]),
                )
            item["form_ids"] = [row["id"] for row in candidates]
            if not item["xed_form"]:
                item["status"] = "no_xed_form"
            elif "uops" not in self._manifests:
                item["status"] = "dataset_unavailable"
            else:
                item["status"] = {0: "unmatched", 1: "matched"}.get(len(candidates), "ambiguous")
        return record

    def _form_rows(self, identifier: str, limit: int, offset: int
                   ) -> tuple[list[sqlite3.Row], str]:
        _page(limit, offset)
        self._require_source("uops")
        for column in ("id", "xed_form", "mnemonic"):
            rows = self._query(
                f"SELECT * FROM forms WHERE {column} = ? ORDER BY id LIMIT ? OFFSET ?",
                (identifier, limit + 1, offset),
            )
            if rows or (offset and self._query(
                f"SELECT 1 FROM forms WHERE {column} = ? LIMIT 1", (identifier,)
            )):
                return rows, column
        raise ReferenceError(f"unknown instruction or form {identifier!r}")

    def get_instruction(self, identifier: str, *, limit: int = 20, offset: int = 0) -> Record:
        """
        Look up a stable form ID, an exact XED form identifier, or a mnemonic.

        :param identifier: Stable ID, XED identifier, or mnemonic in precedence order.
        :param limit: Maximum forms to return.
        :param offset: Starting position in the deterministic form ordering.
        :return: Form details, related intrinsic names, and pagination information.
        """
        rows, matched_by = self._form_rows(identifier, limit, offset)
        forms = []
        for row in rows[:limit]:
            record = json.loads(row["detail"])
            record.update(id=row["id"], architecture=row["architecture"])
            related = self._query(
                """SELECT DISTINCT i.name FROM mappings m
                   JOIN intrinsics i ON i.rowid = m.intrinsic
                   WHERE m.xed_form = ? AND (m.mnemonic = ? OR m.mnemonic = '')
                   ORDER BY i.name""",
                (row["xed_form"], row["mnemonic"]),
            )
            record["intrinsics"] = [item["name"] for item in related]
            cpus = self._query(
                """SELECT DISTINCT microarchitecture FROM measurements
                   WHERE form = ? ORDER BY microarchitecture""",
                (row["rowid"],),
            )
            record["performance_microarchitectures"] = [cpu["microarchitecture"] for cpu in cpus]
            forms.append(record)
        return {
            "identifier": identifier,
            "matched_by": matched_by,
            "forms": forms,
            "next_offset": _next_offset(len(rows), limit, offset),
            "provenance": self._require_source("uops"),
        }

    def list_microarchitectures(self) -> list[Record]:
        """
        List uops.info CPU names present in the snapshot and their recognized aliases.

        :return: Source names and aliases ordered case-insensitively by source name.
        """
        self._require_source("uops")
        return [
            {"name": row["name"], "aliases": list(_CPU_ALIASES.get(row["name"].upper(), ()))}
            for row in self._query("SELECT name FROM microarchitectures ORDER BY name")
        ]

    def list_isa_extensions(self) -> list[Record]:
        """List ISA labels represented by intrinsic and instruction reference records."""
        result: dict[str, set[str]] = {}
        if "intel" in self._manifests:
            for row in self._query(
                """SELECT DISTINCT value FROM intrinsic_filters WHERE kind = 'feature'
                   ORDER BY value COLLATE NOCASE"""
            ):
                result.setdefault(row["value"], set()).add("intel_intrinsics")
        if "uops" in self._manifests:
            for row in self._query(
                """SELECT DISTINCT value FROM form_filters WHERE kind = 'feature'
                   ORDER BY value COLLATE NOCASE"""
            ):
                result.setdefault(row["value"], set()).add("uops_instruction_forms")
        return [
            {"name": name, "available_in": sorted(sources)}
            for name, sources in sorted(result.items(), key=lambda item: item[0].casefold())
        ]

    def get_cpu_features(self, name: str) -> Record:
        """Report authoritative feature data and measured-form evidence separately."""
        cpu = self.resolve_microarchitecture(name)
        rows = self._query(
            """SELECT DISTINCT f.id, f.detail
               FROM measurements m JOIN forms f ON f.rowid = m.form
               WHERE m.microarchitecture = ? ORDER BY f.id""",
            (cpu,),
        )
        observed: dict[str, int] = {}
        for row in rows:
            for feature in json.loads(row["detail"]).get("features", []):
                observed[feature] = observed.get(feature, 0) + 1
        return {
            "microarchitecture": cpu,
            "authoritative_features": None,
            "authoritative_feature_source": None,
            "authoritative_feature_data_available": False,
            "measured_instruction_feature_evidence": [
                {"feature": feature, "measured_form_count": count}
                for feature, count in sorted(observed.items(), key=lambda item: item[0].casefold())
            ],
            "evidence_note": (
                "Counts describe instruction forms with measurements in this dataset; they do "
                "not establish a complete CPU feature set."
            ),
            "provenance": self._require_source("uops"),
        }

    def compare_performance(self, identifier: str, microarchitectures: Sequence[str], *,
                            limit: int = 20, offset: int = 0) -> Record:
        """Compare exact-source measurements without filling gaps from another CPU."""
        if not microarchitectures or len(microarchitectures) > 16:
            raise ReferenceError("microarchitectures must contain between 1 and 16 names")
        results = [
            self.get_performance(identifier, cpu, limit=limit, offset=offset)
            for cpu in microarchitectures
        ]
        return {
            "identifier": identifier,
            "comparisons": results,
            "comparison_note": (
                "Missing measurements remain empty; CPU datasets are not substituted."
            ),
        }

    def resolve_microarchitecture(self, name: str) -> str:
        """
        Resolve a source CPU name or an explicitly supported alias.

        :param name: CPU name or alias, matched case-insensitively.
        :return: The dataset's source name.
        """
        items = self.list_microarchitectures()
        term = name.strip().casefold()
        for item in items:
            if item["name"].casefold() == term:
                return item["name"]
        for item in items:
            if term in item["aliases"]:
                return item["name"]
        raise ReferenceError(f"unknown microarchitecture {name!r} in the uops dataset")

    def get_performance(self, identifier: str, microarchitecture: str, *, limit: int = 20,
                        offset: int = 0) -> Record:
        """
        Retrieve measurements for matching forms on one exact source microarchitecture.

        :param identifier: Stable form ID, XED identifier, or mnemonic.
        :param microarchitecture: CPU source identifier or a documented alias.
        :param limit: Maximum instruction forms to return, including forms with missing data.
        :param offset: Starting position in the deterministic form ordering.
        :return: Per-form measurements, provenance, and pagination information.
        """
        rows, matched_by = self._form_rows(identifier, limit, offset)
        cpu = self.resolve_microarchitecture(microarchitecture)
        forms = []
        for row in rows[:limit]:
            measurements = self._query(
                """SELECT detail FROM measurements WHERE form = ? AND microarchitecture = ?
                   ORDER BY position""",
                (row["rowid"], cpu),
            )
            forms.append({
                "id": row["id"],
                "mnemonic": row["mnemonic"],
                "xed_form": row["xed_form"],
                "performance": [json.loads(item["detail"]) for item in measurements],
            })
        return {
            "identifier": identifier,
            "matched_by": matched_by,
            "microarchitecture": cpu,
            "forms": forms,
            "next_offset": _next_offset(len(rows), limit, offset),
            "provenance": self._require_source("uops"),
        }

    def _search(self, *, source: str, query: str, filters: list[tuple[str, _SearchValue]],
                direct: list[tuple[str, _SearchValue]], limit: int, offset: int) -> SearchPage:
        manifest = self._require_source(source)
        _page(limit, offset)
        if len(query) > 512:
            raise ReferenceError("search query must contain at most 512 characters")
        intrinsic = source == "intel"
        table, index, filter_table, name = (
            ("intrinsics", "intrinsic_search", "intrinsic_filters", "name") if intrinsic
            else ("forms", "instruction_search", "form_filters", "mnemonic")
        )
        clauses: list[str] = []
        values: list[object] = []
        for key, value in filters:
            if value is not None:
                clauses.append(
                    f"EXISTS (SELECT 1 FROM {filter_table} a "
                    "WHERE a.record = t.rowid AND a.kind = ? AND a.value = ?)"
                )
                values.extend((key, str(value).strip().casefold()))
        for clause, value in direct:
            if value is not None:
                clauses.append(clause)
                values.append(value)

        term = query.strip()
        tokens = list(dict.fromkeys(re.findall(r"[^\W_]+", term.casefold())))
        important = [token for token in tokens if token not in _STOP_WORDS] or tokens
        score: str = "0.0"
        joins = ""
        selection: list[object] = []
        if important:
            fts = " OR ".join(f'"{token}"*' for token in important)
            joins = f"""LEFT JOIN (
                SELECT rowid, bm25({index}, 9.0, 3.0, 1.0) AS score
                FROM {index} WHERE {index} MATCH ?
            ) hits ON hits.rowid = t.rowid"""
            score = "coalesce(hits.score, 0.0)"
            clauses.append(f"(hits.rowid IS NOT NULL OR instr(lower(t.{name}), lower(?)) = 1)")
            values.append(term)
            selection.extend((term, term, fts))
            exact_rank = (
                f"CASE WHEN t.{name} = ? THEN 0 "
                f"WHEN instr(lower(t.{name}), lower(?)) = 1 THEN 1 ELSE 2 END"
            )
        elif term:
            clauses.append(f"instr(lower(t.{name}), lower(?)) = 1")
            values.append(term)
            exact_rank = "0"
        else:
            exact_rank = "0"
        where = "WHERE " + " AND ".join(clauses) if clauses else ""
        tie_breaker = "t.name, t.variant_id" if intrinsic else "t.mnemonic, t.id"
        rows = self._query(
            f"""SELECT t.*, {exact_rank} AS exact_rank, {score} AS score
                FROM {table} t {joins} {where}
                ORDER BY exact_rank, score, {tie_breaker} LIMIT ? OFFSET ?""",
            (*selection, *values, limit + 1, offset),
        )
        results = []
        for row in rows[:limit]:
            record = json.loads(row["detail"])
            keys = ("name", "return_type", "technology") if intrinsic else (
                "mnemonic", "source_id", "xed_form", "encoding", "encoding_family",
            )
            summary = {key: record.get(key) for key in (*keys, "features", "categories")}
            summary["description"] = _summary(record["description"])
            if intrinsic:
                summary["id"] = row["variant_id"]
            else:
                summary.update(id=row["id"], architecture=row["architecture"])
            results.append(summary)
        return {
            "results": results,
            "next_offset": _next_offset(len(rows), limit, offset),
            "provenance": manifest,
        }

    def search_intrinsics(self, query: str = "", *, isa_extensions: Sequence[str] = (),
                          input_types: Sequence[str] = (), return_type: str | None = None,
                          vector_width: int | None = None, category: str | None = None,
                          limit: int = 20, offset: int = 0) -> SearchPage:
        """
        Find intrinsic definitions using names, full text, and exact filters.

        :param query: Free text, exact name, or name prefix. An empty query lists records.
        :param isa_extensions: Required CPUID features, all of which must match.
        :param input_types: Required parameter or element types, all of which must match.
        :param return_type: Exact return type.
        :param vector_width: Required width in bits in a parameter or return type.
        :param category: Exact functional category.
        :param limit: Maximum results per page.
        :param offset: Starting position in the deterministic ordering.
        :return: Concise results, provenance, and pagination information.
        """
        return self._search(
            source="intel", query=query, direct=[], limit=limit, offset=offset,
            filters=[
                *(("feature", feature) for feature in isa_extensions),
                *(("input_type", value) for value in input_types),
                ("return_type", return_type), ("vector_width", vector_width),
                ("category", category),
            ],
        )

    def search_instructions(self, query: str = "", *, architecture: str | None = None,
                            mnemonic: str | None = None, isa_extensions: Sequence[str] = (),
                            operand_types: Sequence[str] = (), operand_width: int | None = None,
                            vector_width: int | None = None, memory_operand: bool | None = None,
                            microarchitecture: str | None = None, category: str | None = None,
                            limit: int = 20, offset: int = 0) -> SearchPage:
        """
        Discover instruction forms using names, full text, and exact filters.

        :param query: Free text, mnemonic, or mnemonic prefix. An empty query lists records.
        :param architecture: Architecture identifier, currently x86_64.
        :param mnemonic: Exact assembly mnemonic.
        :param isa_extensions: Required ISA labels, all of which must match.
        :param operand_types: Required operand kinds or element types.
        :param operand_width: Required operand width in bits.
        :param vector_width: Required vector width in bits.
        :param memory_operand: Whether a form must have a memory operand.
        :param microarchitecture: CPU source name or alias with at least one performance record.
        :param category: Exact functional category.
        :param limit: Maximum results per page.
        :param offset: Starting position in the deterministic ordering.
        :return: Concise matching forms, provenance, and pagination information.
        """
        cpu = self.resolve_microarchitecture(microarchitecture) if microarchitecture else None
        return self._search(
            source="uops", query=query, limit=limit, offset=offset,
            direct=[
                ("t.architecture = ?", architecture),
                ("t.mnemonic = ?", mnemonic),
                ("EXISTS (SELECT 1 FROM measurements m "
                 "WHERE m.form = t.rowid AND m.microarchitecture = ?)", cpu),
            ],
            filters=[
                *(("feature", feature) for feature in isa_extensions),
                *(("operand_type", value) for value in operand_types),
                ("operand_width", operand_width), ("vector_width", vector_width),
                ("memory_operand", int(memory_operand) if memory_operand is not None else None),
                ("category", category),
            ],
        )
