"""One-off GCS round trip from a verified, private, standalone BTC snapshot."""
import argparse
import base64
import gzip
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from deploy.ai_bracket_external_backup import CHUNK_BYTES, PREFIX, file_hash, inspect
from research.adaptive_regular_backup import BUCKET


def host_key(alias, action, data):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", alias):
        raise ValueError("use verified SSH alias")
    cmd = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
           alias, "sudo", "-n", "systemd-creds", action]
    if action == "encrypt":
        cmd.append("--with-key=host")
    cmd.extend(["--name=AI_BRACKET_BACKUP", "-", "-"])
    return subprocess.run(cmd, input=data, capture_output=True, timeout=90, check=True).stdout


def gcs_roundtrip(name, data, stage):
    # Avoid passing archive contents through the Windows console.
    target = "gs://" + BUCKET + "/" + name
    upload, download = stage / "send.bin", stage / "readback.bin"
    upload.write_bytes(data)
    for args in (["--if-generation-match=0", upload.name, target], [target, download.name]):
        subprocess.run(["gcloud", "storage", "cp", *args], cwd=stage,
                       capture_output=True, check=True, timeout=180)
    if download.stat().st_size != len(data):
        raise ValueError("readback size")
    result = download.read_bytes()
    upload.unlink()
    download.unlink()
    return result


def stable_hash(path):
    if path.is_symlink() or not path.is_file() or not 512 <= path.stat().st_size <= 2_000_000_000:
        raise ValueError("standalone snapshot required")
    if any(os.path.lexists(str(path) + suffix) for suffix in ("-wal", "-journal", "-shm")):
        raise ValueError("unexpected sidecar")
    return file_hash(path)


def archive(snapshot, expected, receipt, key_op, transfer):
    if os.path.lexists(receipt) or stable_hash(snapshot) != expected:
        raise ValueError("invalid receipt destination or snapshot hash")
    if shutil.disk_usage(receipt.parent).free < 3 * snapshot.stat().st_size + 128 * 1024**2:
        raise ValueError("local scratch space")
    summary = inspect(snapshot, restored=True)
    if (not summary["events"] or any(row[1] not in ("CLOSED", "CANCELED") for row in summary["plans"])
            or any(Decimal(summary["balances"][k]) != 0 for k in ("reserved", "margin", "funding_buffer"))):
        raise ValueError("need reconciled inactive ledger")
    stamp = int(time.time() * 1000)
    with tempfile.TemporaryDirectory(dir=receipt.parent) as d:
        stage = Path(d)

        def send(data):
            digest = hashlib.sha256(data).hexdigest()
            name = f"{PREFIX}{stamp}-{digest}.cred"
            downloaded = transfer(name, data, stage)
            if hashlib.sha256(downloaded).hexdigest() != digest:
                raise ValueError("readback mismatch")
            return {"object": name, "sha256": digest}, downloaded

        key = os.urandom(32)
        wrapped = key_op("encrypt", key)
        if not wrapped or key_op("decrypt", wrapped) != key:
            raise ValueError("host key preflight")
        packed = stage / "packed.gz"
        with snapshot.open("rb") as src, gzip.open(packed, "wb", compresslevel=1) as dst:
            shutil.copyfileobj(src, dst, 1024**2)
        if stable_hash(snapshot) != expected:
            raise ValueError("source changed")
        pieces = []
        with packed.open("rb") as stream:
            while chunk := stream.read(CHUNK_BYTES):
                number = len(pieces)
                nonce = os.urandom(12)
                aad = b"ai-bracket-v2:" + number.to_bytes(8, "big")
                piece, data = send(nonce + AESGCM(key).encrypt(nonce, chunk, aad))
                (stage / str(number)).write_bytes(data)
                pieces.append(piece)
        packed.unlink()
        manifest = {"version": "ai-bracket-backup-v2", "chunks": pieces,
                    "wrapped_key": base64.b64encode(wrapped).decode(),
                    "sqlite_sha256": expected, "summary": summary}
        marker, raw = send(json.dumps(manifest, sort_keys=True).encode())
        saved = json.loads(raw)
        if saved != manifest:
            raise ValueError("manifest")
        restored_key = key_op("decrypt", base64.b64decode(saved["wrapped_key"], validate=True))
        with packed.open("xb") as out:
            for number, piece in enumerate(saved["chunks"]):
                path = stage / str(number)
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != piece["sha256"]:
                    raise ValueError("chunk digest")
                aad = b"ai-bracket-v2:" + number.to_bytes(8, "big")
                out.write(AESGCM(restored_key).decrypt(data[:12], data[12:], aad))
                path.unlink()
        restored = stage / "restored.sqlite"
        with gzip.open(packed, "rb") as src, restored.open("xb") as dst:
            shutil.copyfileobj(src, dst, 1024**2)
        if file_hash(restored) != expected or inspect(restored, restored=True) != summary:
            raise ValueError("restore mismatch")
        if stable_hash(snapshot) != expected:
            raise ValueError("source changed")
        pending = stage / "verified.json"
        pending.write_text(json.dumps(dict(marker, sqlite_sha256=expected, host_bound=True,
            chunks=len(pieces), summary=summary, captured_ms=int(time.time()*1000),
            origin="local-one-off"), sort_keys=True), encoding="utf-8")
        os.link(pending, receipt)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--verified-snapshot", type=Path, required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--receipt", type=Path, required=True)
    p.add_argument("--ssh-alias", required=True)
    p.add_argument("--upload-to-existing-gcs", action="store_true", required=True)
    args = p.parse_args()
    archive(args.verified_snapshot, args.sha256, args.receipt,
            lambda op, data: host_key(args.ssh_alias, op, data), gcs_roundtrip)
    print("local GCS round trip verified")
