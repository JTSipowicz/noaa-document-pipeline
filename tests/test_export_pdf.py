import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from export_pdf import export_pdf


class ExportPdfTests(unittest.TestCase):
    def setUp(self):
        self.temp_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_directory.cleanup)
        self.output = Path(self.temp_directory.name) / "export.pdf"
        self.pdf_bytes = b"%PDF-1.4\n\x00\xfftest\n%%EOF\n"
        self.connection_patch = patch("export_pdf.psycopg.connect")
        self.connect = self.connection_patch.start()
        self.addCleanup(self.connection_patch.stop)
        self.connection = self.connect.return_value.__enter__.return_value
        self.connection.execute.return_value.fetchone.return_value = (
            self.pdf_bytes, hashlib.sha256(self.pdf_bytes).hexdigest()
        )

    def test_exports_exact_bytes_with_parameterized_document_id(self):
        size = export_pdf("postgresql://localhost/noaa", 17, self.output)
        self.assertEqual(size, len(self.pdf_bytes))
        self.assertEqual(self.output.read_bytes(), self.pdf_bytes)
        self.assertEqual(self.connection.execute.call_args.args[1], (17,))

    def test_hash_mismatch_does_not_write_file(self):
        self.connection.execute.return_value.fetchone.return_value = (self.pdf_bytes, "bad-hash")
        with self.assertRaisesRegex(ValueError, "SHA-256 verification failed"):
            export_pdf("postgresql://localhost/noaa", 1, self.output)
        self.assertFalse(self.output.exists())

    def test_missing_pdf_does_not_write_file(self):
        for row in (None, (None, None)):
            with self.subTest(row=row):
                self.connection.execute.return_value.fetchone.return_value = row
                with self.assertRaisesRegex(ValueError, "No stored PDF found"):
                    export_pdf("postgresql://localhost/noaa", 1, self.output)
                self.assertFalse(self.output.exists())

    def test_existing_file_is_not_overwritten(self):
        self.output.write_bytes(b"existing file")
        with self.assertRaises(FileExistsError):
            export_pdf("postgresql://localhost/noaa", 1, self.output)
        self.assertEqual(self.output.read_bytes(), b"existing file")