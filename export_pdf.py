import argparse
import hashlib
import os
from pathlib import Path

import psycopg


def export_pdf(database_url, document_id, output):
    with psycopg.connect(database_url) as connection:
        row = connection.execute(
            """
            SELECT pdf_bytes, sha256
            FROM document_files
            WHERE document_id = %s
            ORDER BY url
            LIMIT 1
            """,
            (document_id,),
        ).fetchone()

    if row is None or row[0] is None:
        raise ValueError(f"No stored PDF found for document {document_id}.")

    pdf_bytes = bytes(row[0])
    if hashlib.sha256(pdf_bytes).hexdigest() != row[1]:
        raise ValueError("SHA-256 verification failed.")

    with output.open("xb") as file:
        file.write(pdf_bytes)

    return len(pdf_bytes)


def main():
    parser = argparse.ArgumentParser(description="Export a stored PDF and verify its SHA-256 hash.")
    parser.add_argument("--document-id", type=int, default=1)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        parser.error("Set DATABASE_URL before exporting a PDF.")

    output = args.output or Path(f"noaa-{args.document_id}.pdf")
    try:
        size = export_pdf(database_url, args.document_id, output)
    except (ValueError, OSError, psycopg.Error) as error:
        parser.exit(1, f"Export failed: {error}\n")

    print(f"Exported {size} bytes; SHA-256 matches.")
    print(output.resolve())


if __name__ == "__main__":
    main()