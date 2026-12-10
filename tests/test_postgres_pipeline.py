import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from spiders.pipelines import PostgresPipeline


class PostgresPipelineTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_directory.cleanup)
        self.files_store = Path(self.temp_directory.name)
        self.pdf_path = self.files_store / "full/example.pdf"
        self.pdf_path.parent.mkdir()
        self.pdf_bytes = b"%PDF-1.4\n\x00\xfftest\n%%EOF\n"
        self.pdf_path.write_bytes(self.pdf_bytes)
        self.pool = MagicMock()
        self.pool.open = AsyncMock()
        self.pool.close = AsyncMock()
        self.connection = MagicMock()
        self.cursor = AsyncMock()
        self.cursor.fetchone.return_value = (17,)
        self.connection.execute = AsyncMock(return_value=self.cursor)
        self.pool.connection.return_value.__aenter__.return_value = self.connection
        self.transaction = self.connection.transaction.return_value
        with patch("spiders.pipelines.AsyncConnectionPool", return_value=self.pool):
            self.pipeline = PostgresPipeline("postgresql://localhost/noaa", self.files_store)
        self.item = {
            "source": "noaa",
            "source_id": "37436",
            "title": "Author's document",
            "doi": None,
            "year": "2020",
            "authors": ["Example Author"],
            "file_urls": ["https://example.com/document.pdf"],
            "files": [{
                "url": "https://example.com/document.pdf",
                "path": "full/example.pdf",
                "checksum": "example-checksum",
                "status": "downloaded",
            }],
        }

    async def test_document_and_files_are_upserted_in_one_transaction(self):
        result = await self.pipeline.process_item(self.item)
        self.assertIs(result, self.item)
        self.assertEqual(self.connection.execute.await_count, 2)
        document_call, file_call = self.connection.execute.await_args_list
        self.assertIn("ON CONFLICT (source, source_id)", document_call.args[0])
        self.assertNotIn(self.item["title"], document_call.args[0])
        self.assertEqual(document_call.args[1][:6], (
            "noaa", "37436", "Author's document", None, "2020", ["Example Author"]
        ))
        self.assertEqual(document_call.args[1][6].obj, self.item)
        self.assertIn("ON CONFLICT (document_id, url)", file_call.args[0])
        self.assertEqual(file_call.args[1], (
            17, "https://example.com/document.pdf",
            str(self.pdf_path.resolve()), "example-checksum",
            hashlib.sha256(self.pdf_bytes).hexdigest(), self.pdf_bytes
        ))
        self.transaction.__aenter__.assert_awaited_once()
        self.transaction.__aexit__.assert_awaited_once_with(None, None, None)

    async def test_failed_download_still_preserves_metadata(self):
        self.item["files"] = []
        self.item["authors"] = None
        await self.pipeline.process_item(self.item)
        self.connection.execute.assert_awaited_once()
        self.assertEqual(self.connection.execute.await_args.args[1][5], [])

    async def test_file_insert_failure_exits_transaction_with_error(self):
        self.connection.execute.side_effect = [self.cursor, RuntimeError("insert failed")]
        with self.assertRaisesRegex(RuntimeError, "insert failed"):
            await self.pipeline.process_item(self.item)
        self.assertIs(self.transaction.__aexit__.await_args.args[0], RuntimeError)

    async def test_cached_file_is_also_stored_in_database(self):
        self.item["files"][0]["status"] = "uptodate"
        await self.pipeline.process_item(self.item)
        file_values = self.connection.execute.await_args.args[1]
        self.assertEqual(file_values[-2], hashlib.sha256(self.pdf_bytes).hexdigest())
        self.assertEqual(file_values[-1], self.pdf_bytes)

    async def test_changed_file_updates_bytes_and_sha256(self):
        await self.pipeline.process_item(self.item)
        first_hash = self.connection.execute.await_args.args[1][-2]
        changed_bytes = b"%PDF-1.4\nchanged\n%%EOF\n"
        self.pdf_path.write_bytes(changed_bytes)
        await self.pipeline.process_item(self.item)
        file_call = self.connection.execute.await_args
        self.assertIn("sha256 = EXCLUDED.sha256", file_call.args[0])
        self.assertIn("pdf_bytes = EXCLUDED.pdf_bytes", file_call.args[0])
        self.assertNotEqual(file_call.args[1][-2], first_hash)
        self.assertEqual(file_call.args[1][-2], hashlib.sha256(changed_bytes).hexdigest())
        self.assertEqual(file_call.args[1][-1], changed_bytes)

    async def test_missing_local_file_prevents_database_writes(self):
        self.pdf_path.unlink()
        with self.assertRaises(FileNotFoundError):
            await self.pipeline.process_item(self.item)
        self.pool.connection.assert_not_called()
        self.connection.execute.assert_not_awaited()

    def test_missing_database_url_is_rejected(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "Set DATABASE_URL"):
                PostgresPipeline.from_crawler(MagicMock())

    async def test_pool_lifecycle(self):
        await self.pipeline.open_spider()
        self.pool.open.assert_awaited_once_with(wait=True)
        await self.pipeline.close_spider()
        self.pool.close.assert_awaited_once()

    async def test_failed_pool_startup_closes_pool(self):
        self.pool.open.side_effect = RuntimeError("connection failed")
        with self.assertRaisesRegex(RuntimeError, "connection failed"):
            await self.pipeline.open_spider()
        self.pool.close.assert_awaited_once()