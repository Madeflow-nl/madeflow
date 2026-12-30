"""Fixed private dump/restore wire; only the host can invoke its own Docker project."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import selectors
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from uuid import UUID

PREFIX = b"C16B_REQUEST "
LIMIT = 8 * 1024 * 1024
ENVIRONMENT = "synthetic-environment"


def encode(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def decode(raw: bytes) -> dict[str, Any]:
    value = json.loads(raw)
    if not isinstance(value, dict) or encode(value) != raw:
        raise ValueError("Canonical bounded protocol object required")
    return value


class RestoreWire:
    def __init__(self) -> None:
        self.nonce = os.environ.get("OFFLINE_PROOF_NONCE", "")
        if not re.fullmatch(r"[a-f0-9]{32}", self.nonce):
            raise ValueError("Fixed isolated restore runner required")
        self.number = 0

    def exchange(self, action: str, body: dict[str, Any]) -> dict[str, Any]:
        self.number += 1
        message = {"id": self.number, "nonce": self.nonce, "action": action, "body": body}
        raw = PREFIX + encode(message) + b"\n"
        if len(raw) > 4096:
            raise ValueError("Oversized request")
        sys.stdout.buffer.write(raw)
        sys.stdout.buffer.flush()
        raw = sys.stdin.buffer.readline(4097)
        if len(raw) > 4096 or not raw.endswith(b"\n"):
            raise ValueError("Missing or oversized reply")
        reply = decode(raw[:-1])
        if (
            set(reply) != {"id", "nonce", "action", "manifest", "manifest_sha256"}
            or type(reply["id"]) is not int
            or reply["id"] != self.number
            or reply["nonce"] != self.nonce
            or reply["action"] != action
            or hashlib.sha256(encode(reply["manifest"])).hexdigest() != reply["manifest_sha256"]
        ):
            raise ValueError("Reply binding differs")
        return reply


class Archive:
    steps = 2

    def __init__(self, compose: list[str], directory: Path, database: str, nonce: str) -> None:
        if not re.fullmatch(r"offline_proof_[a-f0-9]{12}", database):
            raise ValueError("Own isolated database required")
        self.compose, self.directory, self.database, self.nonce = (
            compose,
            directory,
            database,
            nonce,
        )
        self.manifest: dict[str, Any] | None = None
        self.number = 0

    def _tool(self, name: str) -> list[str]:
        return self.compose + [
            "exec",
            "-T",
            "db",
            name,
            "--host=/var/run/postgresql",
            "--username=postgres",
            "--dbname=" + self.database,
        ]

    def close(self) -> None:
        """Subclasses stop their own helper processes; the base wire starts none."""

    def reply(self, raw: bytes) -> bytes:
        request = decode(raw)
        self.number += 1
        if (
            set(request) != {"id", "nonce", "action", "body"}
            or type(request["id"]) is not int
            or request["id"] != self.number
            or request["nonce"] != self.nonce
            or self.number not in (1, 2)
            or request["action"] != ("backup" if self.number == 1 else "restore")
        ):
            raise ValueError("Unexpected protocol order or run")
        body = request["body"]
        if self.number == 1:
            self._backup(body)
        else:
            self._restore(body)
        return self._answer(request["action"])

    def _answer(self, action: str) -> bytes:
        manifest = {"manifest": self.manifest, "manifest_sha256": self._digest()}
        return (
            encode({"id": self.number, "nonce": self.nonce, "action": action, **manifest}) + b"\n"
        )

    def _digest(self) -> str:
        return hashlib.sha256(encode(self.manifest)).hexdigest()

    def _backup(self, body: Any) -> None:
        if (
            not isinstance(body, dict)
            or set(body) != {"generation_uuid", "counter"}
            or type(body["counter"]) is not int
            or not 1 <= body["counter"] <= 999999999
            or type(body["generation_uuid"]) is not str
            or str(UUID(body["generation_uuid"], version=4)) != body["generation_uuid"]
        ):
            raise ValueError("Original control binding required")
        version = subprocess.check_output(  # noqa: S603 - fixed own PG16 command/query
            self._tool("psql") + ["--no-psqlrc", "-Atqc", "SHOW server_version_num"],
            timeout=15,
        ).strip()
        if not re.fullmatch(rb"160[0-9]{3}", version):
            raise ValueError("PostgreSQL 16 required")
        path = self.directory / "restore.dump"
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as target:
            subprocess.run(  # noqa: S603 - fixed own PG16 dump, no caller paths/options
                self._tool("pg_dump") + ["--schema=proof", "--format=custom"],
                stdout=target,
                check=True,
                timeout=30,
            )
            target.flush()
            os.fsync(target.fileno())
        raw = self._bytes()
        self.manifest = {
            "schema": "c16b-backup-proof-v1",
            "database": self.database,
            "environment_id": ENVIRONMENT,
            **body,
            "postgres_version": int(version),
            "dump_bytes": len(raw),
            "dump_sha256": hashlib.sha256(raw).hexdigest(),
        }
        fd = os.open(
            self.directory / "restore-manifest.json", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600
        )
        with os.fdopen(fd, "wb") as target:
            target.write(encode(self.manifest))
            target.flush()
            os.fsync(target.fileno())

    def _bytes(self) -> bytes:
        with (self.directory / "restore.dump").open("rb") as source:
            raw = source.read(LIMIT + 1)
        if not 1 <= len(raw) <= LIMIT or not raw.startswith(b"PGDMP"):
            raise ValueError("Bounded native custom archive required")
        return raw

    def _restore(self, body: Any) -> None:
        if (
            not isinstance(body, dict)
            or set(body) != {"manifest_sha256"}
            or body["manifest_sha256"] != hashlib.sha256(encode(self.manifest)).hexdigest()
            or self.manifest is None
            or (self.directory / "restore-manifest.json").read_bytes() != encode(self.manifest)
        ):
            raise ValueError("Restore manifest differs")
        raw = self._bytes()
        if (
            len(raw) != self.manifest["dump_bytes"]
            or hashlib.sha256(raw).hexdigest() != self.manifest["dump_sha256"]
        ):
            raise ValueError("Archive changed")
        subprocess.run(  # noqa: S603 - exact verified archive bytes, own fixed PG16 target
            self._tool("pg_restore")
            + ["--clean", "--if-exists", "--no-owner", "--exit-on-error", "--single-transaction"],
            input=raw,
            check=True,
            timeout=30,
        )


def run_restore(
    compose: list[str],
    directory: Path,
    database: str,
    module: str = "tests.offline_proof.test_restore_database",
    archive_type: type[Archive] = Archive,
) -> None:
    # Lifecycle: bounded pipe exchange; always stop own proof process before project cleanup.
    nonce = secrets.token_hex(16)
    archive = archive_type(compose, directory, database, nonce)
    command = compose + [
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "--interactive",
        "-e",
        "OFFLINE_PROOF_NONCE=" + nonce,
        "proof",
        "python",
        "-m",
        "unittest",
        module,
        "-v",
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)  # noqa: S603
    assert process.stdout is not None and process.stdin is not None
    pending, deadline, total = b"", time.monotonic() + 180, 0
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Restore proof deadline")
                if not selector.select(timeout=1):
                    continue
                chunk = os.read(process.stdout.fileno(), 4096)
                if not chunk:
                    break
                pending += chunk
                total += len(chunk)
                if total > 65536:
                    raise ValueError("Proof output limit")
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    if len(line) > 4096:
                        raise ValueError("Proof line limit")
                    if line.startswith(PREFIX):
                        process.stdin.write(archive.reply(line[len(PREFIX) :]))
                        process.stdin.flush()
                    else:
                        print(line.decode("utf-8"), flush=True)
                if len(pending) > 4096:
                    raise ValueError("Partial proof line limit")
        if process.wait(timeout=10) != 0 or pending or archive.number != archive.steps:
            raise RuntimeError("Incomplete restore proof")
    finally:
        archive.close()
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        process.stdin.close()
        process.stdout.close()
