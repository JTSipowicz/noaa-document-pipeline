CREATE TABLE IF NOT EXISTS documents (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT,
    doi TEXT,
    publication_date TEXT,
    authors TEXT[] NOT NULL DEFAULT '{}',
    metadata JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (source, source_id)
);

CREATE TABLE IF NOT EXISTS document_files (
    document_id BIGINT NOT NULL REFERENCES documents(id),
    url TEXT NOT NULL,
    storage_path TEXT NOT NULL,
    checksum TEXT,
    PRIMARY KEY (document_id, url)
);

ALTER TABLE document_files
    ADD COLUMN IF NOT EXISTS pdf_bytes BYTEA,
    ADD COLUMN IF NOT EXISTS sha256 TEXT CHECK (sha256 ~ '^[0-9a-f]{64}$');