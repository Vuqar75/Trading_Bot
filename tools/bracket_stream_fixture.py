"""Optional offline size test. Uses a synthetic ledger in a fresh temp directory."""
import shutil
import sys
import tempfile
import time
from pathlib import Path

from tools.bracket_stream_restore import restore
from tests.test_bracket_stream import StreamTest


def main():
    if shutil.disk_usage(tempfile.gettempdir()).free < 4 * 1024**3:
        raise ValueError("need 4 GiB free in temporary directory")
    case = StreamTest()
    try:
        case.setUp()
        db = case.db
        db.executescript("CREATE TABLE padding(data BLOB); PRAGMA wal_autocheckpoint=0;")
        for _ in range(536):
            db.execute("INSERT INTO padding VALUES(zeroblob(1048576))")
            db.commit()
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.executescript("""
            INSERT INTO padding VALUES(zeroblob(8000000));
            INSERT INTO ledger_events VALUES('wal',2);
            INSERT INTO ledger_postings VALUES('wal','ai_bracket:free','USDT','-1');
            INSERT INTO ledger_postings VALUES('wal','external','USDT','1');
        """)
        started = time.monotonic()
        r = restore(str(case.src), case.dst, [sys.executable, "-B", "-"])
        if r["summary"]["events"] != 2 or r["summary"]["balances"]["free"] != "999":
            raise ValueError("missing WAL change")
        print("source_bytes", case.src.stat().st_size, "wal_bytes",
              Path(str(case.src) + "-wal").stat().st_size,
              "elapsed_seconds", round(time.monotonic() - started, 2))
    finally:
        case.doCleanups()


if __name__ == "__main__":
    main()
