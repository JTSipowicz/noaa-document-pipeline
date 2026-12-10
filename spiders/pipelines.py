import asyncio
import hashlib
import os
from pathlib import Path

from itemadapter import ItemAdapter
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool


def read_pdf(path):
    pdf_bytes = path.read_bytes()
    sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    return pdf_bytes, sha256


class PostgresPipeline:
    def __init__(self, database_url, files_store):
        self.files_store = Path(files_store).expanduser().resolve()
        self.pool = AsyncConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=4,
            timeout=10,
            open=False,
        )

    @classmethod
    def from_crawler(cls, crawler):
        database_url = os.environ.get("DATABASE_URL")
        if not database_url:
            raise ValueError("Set DATABASE_URL before running the PostgreSQL pipeline.")
        return cls(database_url, crawler.settings["FILES_STORE"])

    async def open_spider(self):
        try:
            await self.pool.open(wait=True)
        except Exception:
            await self.pool.close()
            raise

    async def close_spider(self):
        await self.pool.close()

    async def process_item(self, item):
        adapter = ItemAdapter(item)
        file_records = []
        for downloaded_file in adapter.get("files", []):
            storage_path = self.files_store / downloaded_file["path"]
            pdf_bytes, sha256 = await asyncio.to_thread(read_pdf, storage_path)
            file_records.append((
                downloaded_file["url"],
                str(storage_path),
                downloaded_file.get("checksum"),
                sha256,
                pdf_bytes,
            ))

        async with self.pool.connection() as connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    """
                    INSERT INTO documents (
                        source, source_id, title, doi, publication_date, authors, metadata
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (source, source_id) DO UPDATE SET
                        title = EXCLUDED.title,
                        doi = EXCLUDED.doi,
                        publication_date = EXCLUDED.publication_date,
                        authors = EXCLUDED.authors,
                        metadata = EXCLUDED.metadata,
                        updated_at = now()
                    RETURNING id
                    """,
                    (
                        adapter["source"],
                        adapter["source_id"],
                        adapter.get("title"),
                        adapter.get("doi"),
                        adapter.get("year"),
                        adapter.get("authors") or [],
                        Jsonb(adapter.asdict()),
                    ),
                )
                document_id = (await cursor.fetchone())[0]
                for file_record in file_records:
                    await connection.execute(
                        """
                        INSERT INTO document_files (
                            document_id, url, storage_path, checksum, sha256, pdf_bytes
                        ) VALUES (%s, %s, %s, %s, %s, %s)
                        ON CONFLICT (document_id, url) DO UPDATE SET
                            storage_path = EXCLUDED.storage_path,
                            checksum = EXCLUDED.checksum,
                            sha256 = EXCLUDED.sha256,
                            pdf_bytes = EXCLUDED.pdf_bytes
                        """,
                        (document_id, *file_record),
                    )
        return item