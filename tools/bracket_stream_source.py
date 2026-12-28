"""Binary stdout only. Requires a quiescent source on a trusted host."""
import hashlib
import os
import stat
import struct
import sys
from pathlib import Path


def identity(path):
    try:
        s = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(s.st_mode):
        raise ValueError("unsafe source")
    return s.st_dev, s.st_ino, s.st_mtime_ns, s.st_ctime_ns, s.st_size


def send(source, out):
    files = [source, Path(str(source) + "-wal")]

    def state():
        if identity(Path(str(source) + "-journal")) is not None:
            raise ValueError("rollback journal present")
        return [identity(p) for p in files]

    before = state()
    if not before[0] or before[0][-1] < 512:
        raise ValueError("missing database")
    sizes = [s[-1] if s else 0 for s in before]
    header = struct.pack(">8sQQ", b"BTCWAL01", *sizes)
    digest = hashlib.sha256(header)
    out.write(header)
    for path, size in zip(files, sizes):
        if not size:
            continue
        with os.fdopen(os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                               | getattr(os, "O_BINARY", 0)), "rb") as src:
            while size:
                chunk = src.read(min(size, 1024 * 1024))
                if not chunk:
                    raise ValueError("short source")
                size -= len(chunk)
                digest.update(chunk)
                out.write(chunk)
    if state() != before:
        raise ValueError("source changed during transfer")
    out.write(digest.digest())
    out.flush()


if __name__ == "__main__":
    send(Path(sys.argv[1]), sys.stdout.buffer)
