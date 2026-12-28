import io
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.bracket_stream_source import send
from tools.bracket_stream_restore import receive, restore


class StreamTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.src = self.base / "пример 1.sqlite"
        self.dst = self.base / "result.sqlite"
        self.cmd = [sys.executable, "-B", "-"]
        self.db = sqlite3.connect(self.src)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            PRAGMA application_id=1095320146;
            PRAGMA journal_mode=WAL;
            CREATE TABLE ledger_events(id TEXT PRIMARY KEY, posting_count INTEGER);
            CREATE TABLE ledger_postings(event_id TEXT REFERENCES ledger_events(id),account TEXT,asset TEXT,amount TEXT);
            CREATE TABLE bracket_plans(id TEXT,payload TEXT,state TEXT);
            CREATE TABLE bracket_fills(id TEXT);
            CREATE TABLE bracket_funding(id TEXT);
            PRAGMA wal_checkpoint(TRUNCATE);
            INSERT INTO ledger_events VALUES('seed',2);
            INSERT INTO ledger_postings VALUES('seed','ai_bracket:free','USDT','1000');
            INSERT INTO ledger_postings VALUES('seed','external','USDT','-1000');
        """)

    def test_committed_wal_only_and_no_overwrite(self):
        self.db.execute("INSERT INTO ledger_events VALUES('pending',0)")
        receipt = restore(str(self.src), self.dst, self.cmd)
        self.assertEqual(receipt["summary"]["events"], 1)
        self.assertEqual(receipt["summary"]["balances"]["free"], "1000")
        with self.assertRaises(ValueError):
            restore(str(self.src), self.dst, self.cmd)

    def test_cli_closed_database(self):
        self.db.close()
        subprocess.run([sys.executable, "-m", "tools.bracket_stream_restore",
                        "--quiescent", str(self.src), str(self.dst), "--", *self.cmd],
                       check=True, stdout=subprocess.PIPE)
        self.assertTrue(self.dst.is_file())

    def test_corruption_truncation_and_extra(self):
        buf = io.BytesIO()
        send(self.src, buf)
        data = buf.getvalue()
        for bad in [data[:120], data[:-1], data + b'x',
                    data[:120] + bytes([data[120] ^ 1]) + data[121:]]:
            with tempfile.TemporaryDirectory() as tmp, self.assertRaises(ValueError):
                receive(io.BytesIO(bad), Path(tmp))

    def test_source_changed(self):
        class Changed(io.BytesIO):
            def write(inner, data):
                if not inner.tell():
                    self.db.executescript("INSERT INTO bracket_fills VALUES('new')")
                return super().write(data)
        with self.assertRaisesRegex(ValueError, "source changed"):
            send(self.src, Changed())

    def test_exit_error(self):
        with self.assertRaisesRegex(ValueError, "sender failed"):
            restore(str(self.src), self.dst, [sys.executable, "-c",
                    "import sys; exec(sys.stdin.buffer.read()); sys.exit(3)"])
        self.assertFalse(self.dst.exists())

    def test_invalid_ledger(self):
        self.db.executescript("UPDATE ledger_postings SET amount='1'")
        with self.assertRaisesRegex(ValueError, "unbalanced"):
            restore(str(self.src), self.dst, self.cmd)
        self.assertFalse(self.dst.exists())

    def test_journal(self):
        Path(str(self.src) + "-journal").touch()
        with self.assertRaisesRegex(ValueError, "journal"):
            send(self.src, io.BytesIO())
