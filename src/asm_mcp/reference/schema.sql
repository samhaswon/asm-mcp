PRAGMA user_version = 1;

CREATE TABLE datasets (
    source TEXT PRIMARY KEY,
    manifest TEXT NOT NULL CHECK (json_valid(manifest))
);

CREATE TABLE forms (
    rowid INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL REFERENCES datasets(source),
    source_id TEXT NOT NULL,
    architecture TEXT NOT NULL,
    mnemonic TEXT NOT NULL COLLATE NOCASE,
    xed_form TEXT COLLATE NOCASE,
    detail TEXT NOT NULL CHECK (json_valid(detail)),
    UNIQUE (source, source_id)
);

CREATE INDEX forms_mnemonic ON forms(mnemonic, id);
CREATE INDEX forms_xed ON forms(xed_form, mnemonic, id);

CREATE TABLE intrinsics (
    rowid INTEGER PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE,
    variant_id TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL REFERENCES datasets(source),
    detail TEXT NOT NULL CHECK (json_valid(detail))
);

CREATE INDEX intrinsics_name ON intrinsics(name, variant_id);

CREATE TABLE mappings (
    intrinsic INTEGER NOT NULL REFERENCES intrinsics(rowid),
    position INTEGER NOT NULL,
    mnemonic TEXT COLLATE NOCASE,
    xed_form TEXT COLLATE NOCASE,
    PRIMARY KEY (intrinsic, position)
) WITHOUT ROWID;

CREATE INDEX mappings_xed ON mappings(xed_form, mnemonic);

CREATE TABLE form_filters (
    record INTEGER NOT NULL REFERENCES forms(rowid),
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (record, kind, value)
) WITHOUT ROWID;

CREATE TABLE intrinsic_filters (
    record INTEGER NOT NULL REFERENCES intrinsics(rowid),
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (record, kind, value)
) WITHOUT ROWID;

CREATE TABLE microarchitectures (
    name TEXT PRIMARY KEY COLLATE NOCASE
);

CREATE TABLE measurements (
    form INTEGER NOT NULL REFERENCES forms(rowid),
    position INTEGER NOT NULL,
    microarchitecture TEXT NOT NULL COLLATE NOCASE REFERENCES microarchitectures(name),
    kind TEXT NOT NULL CHECK (kind IN ('measured', 'modeled', 'unspecified')),
    detail TEXT NOT NULL CHECK (json_valid(detail)),
    PRIMARY KEY (form, position)
) WITHOUT ROWID;

CREATE INDEX measurements_cpu ON measurements(microarchitecture, form);

CREATE VIRTUAL TABLE instruction_search USING fts5(name, description, keywords);
CREATE VIRTUAL TABLE intrinsic_search USING fts5(name, description, keywords);
