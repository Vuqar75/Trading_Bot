import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from tools import bracket_local_archive as m


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.src = self.root / "input.sqlite"
        self.receipt = self.root / "verified.json"
        with closing(sqlite3.connect(self.src)) as db:
            db.executescript("""
            PRAGMA application_id=1095320146;
            CREATE TABLE ledger_events(id TEXT PRIMARY KEY, posting_count INTEGER);
            CREATE TABLE ledger_postings(event_id TEXT REFERENCES ledger_events(id),account TEXT,asset TEXT,amount TEXT);
            CREATE TABLE bracket_plans(id TEXT,payload TEXT,state TEXT);
            CREATE TABLE bracket_fills(id TEXT);
            CREATE TABLE bracket_funding(id TEXT);
            INSERT INTO ledger_events VALUES('seed',2);
            INSERT INTO ledger_postings VALUES('seed','ai_bracket:free','USDT','1000');
            INSERT INTO ledger_postings VALUES('seed','external','USDT','-1000');
            INSERT INTO bracket_plans VALUES('a','{}','{"status":"CLOSED"}');
            """)
        self.digest = m.file_hash(self.src)
        self.objects = {}

    def transfer(self, name, data, stage):
        self.assertNotIn(name, self.objects)
        self.objects[name] = data
        return self.objects[name]

    def run_copy(self, op=lambda action, key: key[::-1], transfer=None):
        m.archive(self.src, self.digest, self.receipt, op, transfer or self.transfer)

    @patch.object(m, "CHUNK_BYTES", 100)
    def test_roundtrip(self):
        self.run_copy()
        r = json.loads(self.receipt.read_text())
        self.assertGreater(r["chunks"], 1)
        self.assertEqual(r["sqlite_sha256"], self.digest)
        self.assertEqual(r["summary"]["balances"]["free"], "1000")
        self.assertEqual(len(self.objects), r["chunks"] + 1)
        self.assertEqual(set(self.root.iterdir()), {self.src, self.receipt})
        with self.assertRaises(ValueError):
            self.run_copy()

    def test_failure(self):
        with self.assertRaisesRegex(ValueError, "readback"):
            self.run_copy(transfer=lambda name, data, stage: data[:-1])
        self.assertFalse(self.receipt.exists())

    def test_changed_key(self):
        with self.assertRaisesRegex(ValueError, "preflight"):
            self.run_copy(op=lambda action, key: b"wrong")
        self.assertFalse(self.objects)

    def test_active_or_margin(self):
        for sql in ["UPDATE bracket_plans SET state='{}'",
                    "DELETE FROM bracket_plans; UPDATE ledger_postings SET account='ai_bracket:margin' WHERE account='ai_bracket:free'"]:
            with closing(sqlite3.connect(self.src)) as db:
                db.executescript(sql)
            self.digest = m.file_hash(self.src)
            with self.assertRaisesRegex(ValueError, "inactive"):
                self.run_copy()
        self.assertFalse(self.objects)

    def test_source_mismatch(self):
        self.digest = "0"*64
        with self.assertRaises(ValueError):
            self.run_copy()
        self.assertFalse(self.objects)
