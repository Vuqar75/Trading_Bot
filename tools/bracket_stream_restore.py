"""Private local restore from a trusted, binary, non-PTY Python subprocess."""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import struct
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from deploy.ai_bracket_external_backup import file_hash, inspect


def receive(stream, directory):
    header = stream.read(24)
    magic, db_size, wal_size = struct.unpack(">8sQQ", header)
    if magic != b"BTCWAL01" or db_size < 512 or db_size + wal_size > 2_000_000_000:
        raise ValueError("bad stream header")
    if shutil.disk_usage(directory).free < 3 * (db_size + wal_size) + 64 * 1024**2:
        raise ValueError("insufficient local staging space")
    digest = hashlib.sha256(header)
    raw = directory / "source.sqlite"
    for path, size in ((raw, db_size), (directory / "source.sqlite-wal", wal_size)):
        if not size:
            continue
        with path.open("xb") as target:
            while size:
                data = stream.read(min(size, 1024 * 1024))
                if not data:
                    raise ValueError("truncated stream")
                target.write(data)
                size -= len(data)
                digest.update(data)
            target.flush()
            os.fsync(target.fileno())
    if stream.read(32) != digest.digest() or stream.read(1):
        raise ValueError("stream digest or framing")
    return raw, digest.hexdigest()


def restore(source, output, command):
    # output.parent must already be private, including its inherited Windows ACL.
    if not command or output.exists() or output.is_symlink():
        raise ValueError("need a transport and an unused destination")
    sender = Path(__file__).with_name("bracket_stream_source.py").read_bytes()
    program = b"import sys\nsys.argv = ['stream', " + ascii(source).encode() + b"]\n" + sender
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp).resolve()
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
            try:
                proc.stdin.write(program)
                proc.stdin.close()
                raw, digest = receive(proc.stdout, stage)
                if proc.wait(timeout=60):
                    raise ValueError("sender failed")
            except BaseException:
                proc.kill()
                raise
        snapshot = stage / "verified.sqlite"
        # Open the private copy normally so SQLite recovers committed WAL frames.
        with closing(sqlite3.connect(raw)) as src, closing(sqlite3.connect(snapshot)) as dst:
            src.execute("PRAGMA trusted_schema=OFF")
            if src.execute("PRAGMA application_id").fetchone()[0] != 0x41494252:
                raise ValueError("wrong application")
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
        summary = inspect(snapshot, restored=True)
        if not summary["events"]:
            raise ValueError("empty ledger")
        receipt = {"stream_sha256": digest, "sqlite_sha256": file_hash(snapshot),
                   "summary": summary}
        # Exclusive hard link on the same volume. Never replace an existing file.
        os.link(snapshot, output)
        return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiescent", action="store_true", required=True)
    parser.add_argument("source")
    parser.add_argument("output", type=Path)
    parser.add_argument("transport", nargs="+")
    args = parser.parse_args()
    receipt = restore(args.source, args.output, args.transport)
    print(json.dumps({"sqlite_sha256": receipt["sqlite_sha256"],
                      "stream_sha256": receipt["stream_sha256"],
                      "events": receipt["summary"]["events"]}))
