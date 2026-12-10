NOAA Document Ingestion Pipeline
================================

An end-to-end pipeline that crawls the [NOAA Institutional Repository](https://repository.library.noaa.gov/),
extracts citation metadata from each document page, downloads the PDFs, and loads
everything into PostgreSQL inside a single transaction per document.

	NOAA repository ──► Scrapy spider ──► FilesPipeline (PDF download)
	                                            │
	                                            ▼
	                    PostgresPipeline (async psycopg 3 pool, one transaction per item)
	                                            │
	                                            ▼
	                    PostgreSQL: documents (metadata, JSONB) + document_files (PDF BYTEA, SHA-256)

Highlights:

- Polite crawling: obeys robots.txt, download delay, AutoThrottle.
- Atomic writes: a document and its files are committed together or rolled back together.
- Idempotent re-runs: `ON CONFLICT` upserts keyed on `(source, source_id)` and `(document_id, url)`.
- Integrity: PDFs stored as `BYTEA` with a SHA-256 fingerprint; `export_pdf.py` verifies the hash before writing.
- Search: raw metadata kept as `JSONB`; experiment with a GIN full-text index on titles.
- Local stack via Docker Compose (PostgreSQL 17 + pgAdmin); unit tests use mocks, no live DB needed.

Command Sheet
=============

All terminal commands below run from the repository root unless stated otherwise.
Prerequisites: Python 3 with venv support, Docker Engine, and Docker Compose v2.
On Ubuntu/Debian, missing venv support usually requires the python3-venv package.
The credentials in docker-compose.yaml and below are local-only sample values, not secrets; never reuse them in production.

1. Open the project and prepare Python
--------------------------------------

	cd noaa-document-pipeline
	python3 -m venv .venv
	source .venv/bin/activate
	python -m pip install -r requirements.txt
	python -m scrapy version

If .venv already exists, skip creating it and just activate it.
In VS Code, select .venv/bin/python using Python: Select Interpreter.
Use the virtual environment rather than --break-system-packages.

2. Start PostgreSQL and pgAdmin
-------------------------------

	docker compose version
	docker compose up -d
	docker compose ps
	docker compose exec postgres pg_isready -U jamessip -d noaa

Continue when pg_isready reports accepting connections. If it is still starting,
rerun the readiness command. To inspect startup problems:

	docker compose logs --tail=50 postgres

Current connection settings:

	PostgreSQL from host:       127.0.0.1:5433
	PostgreSQL from pgAdmin:    postgres:5432
	Database:                  noaa
	PostgreSQL username:       jamessip
	PostgreSQL password:       password
	pgAdmin URL:               http://localhost:5050
	pgAdmin login email:       admin@noaa.com
	pgAdmin login password:    password

In pgAdmin, register a server with host postgres, port 5432, maintenance database
noaa, username jamessip, and password password. Open the Query Tool on noaa.
The pgAdmin login and the PostgreSQL server login are separate accounts.

3. Create or update the database schema
---------------------------------------

	docker compose exec -T postgres psql -U jamessip -d noaa -v ON_ERROR_STOP=1 -1 < schema.sql

This uses psql inside the container; a host psql installation is not required.
The current Compose file does NOT automatically run schema.sql at startup.
The script creates missing tables and adds pdf_bytes and sha256 to existing
document_files tables. It does not drop records. Other changes may need migrations.
Alternatively, run the ENTIRE schema.sql file in pgAdmin, including ALTER TABLE,
and commit if auto-commit is disabled. Do not use DROP TABLE for normal setup.

4. Set the connection and run a small crawl
------------------------------------------

	export DATABASE_URL='postgresql://jamessip:password@127.0.0.1:5433/noaa'
	python -m scrapy runspider spiders/noaa_WEB.py -o documents.jsonl

DATABASE_URL must be set in the same terminal that runs the spider or exporter.
The current spider begins closing after 10 successfully processed items.
In-flight items can finish afterward, so the final count may slightly exceed 10.
Database write errors do not count toward that limit. Ctrl+C once requests a
graceful shutdown; pressing it twice forces an unclean shutdown.

For a 100-item run without editing the spider:

	python -m scrapy runspider spiders/noaa_WEB.py -s CLOSESPIDER_ITEMCOUNT=100 -o documents.jsonl

The -o option appends successful items to the JSONL feed. It can contain repeated
items across runs even though database upserts prevent duplicate identities.
The feed excludes failed pipeline items and does not contain PDF bytes.

Downloads made from the repository root are cached in ./raw/full/.
To reuse downloads previously made while inside the spiders directory:

	python -m scrapy runspider spiders/noaa_WEB.py -s FILES_STORE=spiders/raw

Optional HTTP response caching for local tests (cached pages may be stale):

	python -m scrapy runspider spiders/noaa_WEB.py -s HTTPCACHE_ENABLED=True

Each item stores document metadata and file records in one transaction.
PDF bytes are stored as BYTEA; sha256 is their 64-character content fingerprint.
The original local path and Scrapy checksum are also retained. Cached PDFs are
ingested too. A missing local file fails before database writes. A database write
failure rolls back that item, but does not remove its local PDF. There is no durable
database retry queue; rerun the crawl to retry. A later failed download does not
delete previously stored file records.
Upserts update existing rows by (source, source_id) and (document_id, url).
They do not retain previous PDF versions or deduplicate different URLs by content.
Each in-flight item holds its PDFs in memory; large files increase memory usage.

5. Inspect the data in pgAdmin
------------------------------

Run these SQL statements in the Query Tool, not the shell:

	SELECT count(*) FROM documents;

	SELECT id, source_id, title, updated_at
	FROM documents
	ORDER BY updated_at DESC
	LIMIT 10;

	SELECT document_id, url, sha256,
		   octet_length(pdf_bytes) AS pdf_size_bytes
	FROM document_files
	ORDER BY document_id;

End every SQL statement with a semicolon. Older rows can have NULL PDF bytes
and hashes until recrawled. Refresh pgAdmin's table tree after schema changes.

6. Export a PDF and verify its hash
-----------------------------------

	python export_pdf.py --document-id 1 --output verified-1.pdf
	xdg-open verified-1.pdf

The exporter verifies SHA-256 before writing. It refuses to overwrite an existing
file; choose a new --output name. For documents with several files, it exports
the first URL in alphabetical order. Output paths are relative to your terminal.
Newly stored PDF bytes are included in database backups; retain local files for
the download cache and older rows without bytes. Update storage_path if files move.

If your terminal is already inside spiders instead of the repository root:

	python ../export_pdf.py --document-id 1 --output another-copy.pdf

7. Experiment with a GIN title index in pgAdmin
----------------------------------------------

	CREATE INDEX IF NOT EXISTS documents_title_fts_idx
	ON documents USING GIN (
		to_tsvector('english', coalesce(title, ''))
	);

	SELECT id, title
	FROM documents
	WHERE to_tsvector('english', coalesce(title, ''))
		  @@ websearch_to_tsquery('english', 'air quality');

	EXPLAIN (ANALYZE, BUFFERS)
	SELECT id, title
	FROM documents
	WHERE to_tsvector('english', coalesce(title, ''))
		  @@ websearch_to_tsquery('english', 'air quality');

This searches titles, not PDF contents. PDF content search requires text extraction.
Small tables may use a sequential scan even when a suitable index exists.

8. Tests and shutdown
----------------------

	python -m unittest discover -s tests -v
	docker compose down

The tests use mocked database connections and do not require a live server.
docker compose down preserves the named PostgreSQL data volume.
Do NOT add --volumes unless you intend to delete the database contents.

Next session quick start:

	cd noaa-document-pipeline
	source .venv/bin/activate
	docker compose up -d
	docker compose exec postgres pg_isready -U jamessip -d noaa
	export DATABASE_URL='postgresql://jamessip:password@127.0.0.1:5433/noaa'
	python -m scrapy runspider spiders/noaa_WEB.py

Troubleshooting
---------------

externally-managed-environment:
	Activate .venv before installing Python packages.
Set DATABASE_URL:
	Export it again in the terminal running the command.
Authentication error on port 5432:
	Use host port 5433. Port 5432 may belong to a different PostgreSQL server.
Authentication error on port 5433:
	An existing volume may have an older password. Editing POSTGRES_PASSWORD in
	Compose does not change credentials in an initialized database.
Connection refused:
	Check docker compose ps, pg_isready, and PostgreSQL logs.
Missing sha256 or pdf_bytes column:
	Rerun the full schema initialization command against the same noaa database.
Cannot open export_pdf.py:
	Run from the root, or use ../export_pdf.py from inside spiders.
File exists:
	Choose a different --output filename; existing PDFs are protected.

The database bootstrap user is a superuser and pgAdmin's port is published on
all host interfaces. Keep this configuration for local learning, not production.
