"""Local provider fake with independent physical events and removable receipt evidence."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from tests.offline_proof.signed_receipt_fixture import encode

PROVIDER_SCHEMA = """
CREATE TABLE proof.provider_effect_receipt (tenant_id int, operation uuid,
    receipt bytea NOT NULL, PRIMARY KEY(tenant_id,operation));
"""


def _binding(command: dict[str, Any], request_hash: bytes) -> dict[str, Any]:
    if (
        type(request_hash) is not bytes
        or len(request_hash) != 32
        or hashlib.sha256(b"command-json-ascii-v1\n" + encode(command)).digest() != request_hash
        or command.get("effect") is not True
    ):
        raise ValueError("Original effect command hash required")
    return {
        "schema": "restore-provider-proof-v1",
        "request_hash": request_hash.hex(),
        "effect_kind": "synthetic-mail",
        **{
            k: command[k]
            for k in ("tenant", "actor", "workspace", "generation", "epoch", "operation")
        },
    }


class Provider:
    def __init__(self, directory: Path) -> None:
        self.path = directory / "provider.sqlite"
        if not self.path.is_file():
            raise FileNotFoundError("Independent provider log missing")

    @classmethod
    def initialize(cls, directory: Path) -> Provider:
        fd = os.open(directory / "provider.sqlite", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        provider = cls(directory)
        with closing(sqlite3.connect(provider.path)) as db, db:
            for name in ("executions", "receipts"):
                db.execute(
                    f"CREATE TABLE {name} (tenant INTEGER, operation TEXT, receipt BLOB NOT NULL, PRIMARY KEY(tenant,operation))"
                )  # noqa: S608 - fixed two table names
        return provider

    def execute_for_test(self, command: dict[str, Any], request_hash: bytes) -> bytes:
        binding = _binding(command, request_hash)
        key = (binding["tenant"], binding["operation"])
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute(
                "SELECT receipt FROM executions WHERE tenant=? AND operation=?", key
            ).fetchone()
            if old is not None:
                receipt = json.loads(old[0])
                if any(receipt.get(k) != v for k, v in binding.items()):
                    raise ValueError("Provider operation reused with different binding")
                return bytes(old[0])
            raw = encode({**binding, "execution_id": str(uuid4()), "outcome": "executed"})
            db.execute("INSERT INTO executions VALUES (?,?,?)", (*key, raw))
            db.execute("INSERT INTO receipts VALUES (?,?,?)", (*key, raw))
            return raw

    def remove_receipt_for_test(self, tenant: int, operation: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM receipts WHERE tenant=? AND operation=?", (tenant, operation))

    def executions(self) -> list[tuple[int, str, bytes]]:
        with closing(sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)) as db:
            return db.execute(
                "SELECT tenant,operation,receipt FROM executions ORDER BY tenant,operation"
            ).fetchall()

    def reconcile(self, command: dict[str, Any], request_hash: bytes) -> dict[str, Any]:
        unknown = {"status": "unknown", "may_execute": False, "receipt": None}
        try:
            binding = _binding(command, request_hash)
            with closing(sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)) as db:
                row = db.execute(
                    "SELECT receipt FROM receipts WHERE tenant=? AND operation=?",
                    (binding["tenant"], binding["operation"]),
                ).fetchone()
            if row is None:
                return unknown
            receipt = json.loads(row[0])
            if not isinstance(receipt, dict):
                return unknown
            execution_id = receipt.get("execution_id")
            if (
                type(execution_id) is not str
                or str(UUID(execution_id, version=4)) != execution_id
                or encode({**binding, "execution_id": execution_id, "outcome": "executed"})
                != bytes(row[0])
            ):
                return unknown
            return {"status": "provider-executed", "may_execute": False, "receipt": bytes(row[0])}
        except (ValueError, KeyError, TypeError, sqlite3.Error):
            return unknown
