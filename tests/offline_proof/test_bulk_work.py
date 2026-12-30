"""Explicit M-volume server proof with original unique commands and real signed receipts."""

from __future__ import annotations

import hashlib
import json
import os
import unittest
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from tests.offline_proof.admission_fixture import (
    ADMISSION_SCHEMA,
    AdmissionIssuer,
    issue_registered,
)
from tests.offline_proof.journal_fixture import SCHEMA, connect
from tests.offline_proof.signed_receipt_fixture import (
    SIGNED_SCHEMA,
    AckIssuer,
    apply_signed,
    encode,
)

SIZE = 10000
# Framed export: per row tenant, phase, original and (empty for pending) ACK, in cursor order.
EXPORT_FORMAT = b"offline-bulk-work-v1\n"
INPUT_SCHEMA = """
CREATE TABLE proof.bulk_input(tenant_id int NOT NULL, object_id int NOT NULL,
    phase int NOT NULL CHECK(phase BETWEEN 0 AND 2), operation uuid UNIQUE NOT NULL,
    command jsonb NOT NULL, original bytea NOT NULL, PRIMARY KEY(tenant_id,object_id,phase));
"""


def command_for(tenant: int, ordinal: int, phase: int) -> dict[str, Any]:
    if tenant not in (1, 2) or not 0 <= ordinal < SIZE or phase not in (0, 1, 2):
        raise ValueError("Fixed bulk identity required")
    serial = ((tenant - 1) * SIZE + ordinal) * 3 + phase + 1
    return {
        "schema": "command-proof-v1",
        "tenant": tenant,
        "actor": "writer_a" if tenant == 1 else "writer_b",
        "workspace": "workspace-a" if tenant == 1 else "workspace-b",
        "generation": 1,
        "epoch": 1,
        "operation": f"00000009-0000-4000-8000-{serial:012d}",
        "object_id": (tenant - 1) * SIZE + ordinal + 1,
        "base_revision": phase,
        "value": (12, 15, 18)[phase],
        "effect": True,
    }


class BulkWorkProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Explicit isolated runner required; skip is not evidence")
        self.owner = self.connection("postgres")
        self.observer = self.connection("postgres")
        self.writers = [self.connection("writer_a"), self.connection("writer_b")]
        self.owner.execute(SCHEMA + ADMISSION_SCHEMA + SIGNED_SCHEMA + INPUT_SCHEMA)
        self.owner.execute("UPDATE proof.admission_clock SET instant='2026-11-04 12:00:00+00'")
        self.issuer, self.admission = AckIssuer(), AdmissionIssuer()

    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        db = connect(role)
        self.addCleanup(db.close)
        return db

    def arrange(self) -> None:
        for tenant, writer in enumerate(self.writers, 1):
            writer.execute(
                "INSERT INTO proof.parent(id,tenant_id,value) "
                "SELECT n,%s,10 FROM generate_series(%s::integer,%s::integer) n",
                (tenant, (tenant - 1) * SIZE + 1, tenant * SIZE),
            )
            ticket = issue_registered(self.owner, writer, self.admission)
            row = self.observer.execute(
                "SELECT epoch,actor,workspace,generation,command_schema,ticket,trust "
                "FROM proof.admission_ticket WHERE tenant_id=%s",
                (tenant,),
            ).fetchone()
            first = command_for(tenant, 0, 0)
            self.assertEqual(
                row,
                (
                    1,
                    first["actor"],
                    first["workspace"],
                    1,
                    first["schema"],
                    ticket,
                    self.admission.trust,
                ),
            )
        # Store every original preimage before any command is submitted.
        self.input_hash = hashlib.sha256()
        with self.owner.cursor().copy("COPY proof.bulk_input FROM STDIN") as copy:
            for tenant in (1, 2):
                for ordinal in range(SIZE):
                    for phase in range(3):
                        command = command_for(tenant, ordinal, phase)
                        original = b"command-json-ascii-v1\n" + encode(command)
                        self.input_hash.update(len(original).to_bytes(4, "big") + original)
                        copy.write_row(
                            (
                                tenant,
                                command["object_id"],
                                phase,
                                command["operation"],
                                Jsonb(command),
                                original,
                            )
                        )
        self.assertEqual(
            self.observer.execute(
                "SELECT count(*),count(DISTINCT operation),"
                "count(*) FILTER(WHERE original=proof.command_bytes(command)) FROM proof.bulk_input"
            ).fetchone(),
            (60000, 60000, 60000),
        )

    def counts(self) -> dict[str, int]:
        result = {}
        for table in (
            "parent",
            "journal",
            "bulk_input",
            "command_receipt",
            "signed_ack",
            "command_audit",
            "command_intent",
            "admission_ticket",
        ):
            row = self.observer.execute(
                sql.SQL("SELECT count(*) FROM proof.{}").format(sql.Identifier(table))
            ).fetchone()
            assert row is not None
            result[table] = int(row[0])
        return result

    def verify_all(self) -> dict[str, int]:
        counts = self.counts()
        self.assertEqual(
            counts,
            {
                "parent": 20000,
                "journal": 60000,
                "bulk_input": 60000,
                "command_receipt": 40000,
                "signed_ack": 40000,
                "command_audit": 40000,
                "command_intent": 40000,
                "admission_ticket": 2,
            },
        )
        self.assertEqual(
            self.observer.execute(
                "SELECT count(*) FROM proof.parent WHERE value=15 AND revision=2"
            ).fetchone(),
            (20000,),
        )
        self.assertEqual(
            self.observer.execute(
                "SELECT i.tenant_id,i.phase,count(*),count(r.operation),count(s.operation),"
                "count(a.operation),count(e.operation),"
                "count(*) FILTER(WHERE r.request_hash=sha256(i.original) AND r.object_id=i.object_id "
                "AND r.revision=i.phase+1 AND r.actor=i.command->>'actor' "
                "AND r.workspace=i.command->>'workspace' AND r.epoch=1 AND r.generation=1 "
                "AND e.state='blocked' AND a.object_id=i.object_id AND a.revision=r.revision) "
                "FROM proof.bulk_input i LEFT JOIN proof.command_receipt r USING(tenant_id,operation) "
                "LEFT JOIN proof.signed_ack s USING(tenant_id,operation) "
                "LEFT JOIN proof.command_audit a USING(tenant_id,operation) "
                "LEFT JOIN proof.command_intent e USING(tenant_id,operation) "
                "GROUP BY i.tenant_id,i.phase ORDER BY i.tenant_id,i.phase"
            ).fetchall(),
            [
                (t, p, 10000, *(([10000] * 5) if p < 2 else ([0] * 5)))
                for t in (1, 2)
                for p in range(3)
            ],
        )
        for tenant, writer in enumerate(self.writers, 1):
            for table, expected in (("parent", 10000), ("journal", 30000)):
                self.assertEqual(
                    writer.execute(
                        sql.SQL(
                            "SELECT count(*),min(tenant_id),max(tenant_id) FROM proof.{}"
                        ).format(sql.Identifier(table))
                    ).fetchone(),
                    (expected, tenant, tenant),
                )
        self.assertEqual(self.issuer.calls, 40000)
        return counts

    def rejected_and_retries(self) -> None:
        before = self.counts()
        for tenant, writer in enumerate(self.writers, 1):
            original = command_for(tenant, 0, 1)
            saved = self.observer.execute(
                "SELECT envelope FROM proof.signed_ack WHERE tenant_id=%s AND operation=%s",
                (tenant, original["operation"]),
            ).fetchone()
            self.assertEqual((apply_signed(self.owner, writer, original, None),), saved)
            pending = command_for(tenant, 0, 2)
            for changed in (
                {**original, "value": 99},
                {**pending, "actor": "writer_b" if tenant == 1 else "writer_a"},
                {**pending, "tenant": 3 - tenant},
                {**pending, "object_id": command_for(3 - tenant, 0, 2)["object_id"]},
            ):
                with self.assertRaises(psycopg.Error):
                    apply_signed(self.owner, writer, changed, self.issuer)
            self.owner.execute(
                "UPDATE proof.command_authority SET allowed=false WHERE tenant_id=%s", (tenant,)
            )
            try:
                with self.assertRaises(psycopg.Error):
                    apply_signed(self.owner, writer, pending, self.issuer)
            finally:
                self.owner.execute(
                    "UPDATE proof.command_authority SET allowed=true WHERE tenant_id=%s", (tenant,)
                )
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.issuer.calls, 40000)

    def test_full_two_tenant_m_work_is_original_and_pending_is_never_accepted(self) -> None:
        self.arrange()
        delivered = hashlib.sha256()
        for tenant, writer in enumerate(self.writers, 1):
            for ordinal in range(SIZE):
                for phase in (0, 1):
                    command = command_for(tenant, ordinal, phase)
                    envelope = apply_signed(self.owner, writer, command, self.issuer)
                    saved = self.observer.execute(
                        "SELECT envelope FROM proof.signed_ack WHERE tenant_id=%s AND operation=%s",
                        (tenant, command["operation"]),
                    ).fetchone()
                    self.assertEqual(saved, (envelope,))
                    delivered.update(len(envelope).to_bytes(4, "big") + envelope)
            print(f"BULK WORK ACCEPTED tenant={tenant} receipts={2 * SIZE}", flush=True)
        counts = self.verify_all()
        self.rejected_and_retries()
        self.verify_all()
        # A bounded cursor hashes the actual stored original inputs and ACKs in stable order.
        digest, final_inputs, final_acks = hashlib.sha256(), hashlib.sha256(), hashlib.sha256()
        export = Path(os.environ["OFFLINE_PROOF_EXPORT"]) / "bulk-work.bin"
        exported, written = hashlib.sha256(), 0

        def emit(part: bytes) -> None:
            nonlocal written
            output.write(part)
            exported.update(part)
            written += len(part)

        with (
            self.observer.transaction(),
            self.observer.cursor(name="bulk_originals") as cursor,
            export.open("xb") as output,
        ):
            emit(EXPORT_FORMAT + encode(self.issuer.trust) + b"\n")
            cursor.execute(
                "SELECT i.tenant_id,i.phase,i.original,s.envelope FROM proof.bulk_input i "
                "LEFT JOIN proof.signed_ack s USING(tenant_id,operation) "
                "ORDER BY i.tenant_id,i.object_id,i.phase"
            )
            cursor.itersize = 128
            for tenant, phase, original, envelope in cursor:
                final_inputs.update(len(original).to_bytes(4, "big") + original)
                if phase == 2:
                    self.assertIsNone(envelope)
                else:
                    final_acks.update(len(envelope).to_bytes(4, "big") + envelope)
                ack = envelope or b""
                emit(bytes((tenant, phase)) + len(original).to_bytes(4, "big") + original)
                emit(len(ack).to_bytes(4, "big") + ack)
                for part in (
                    str(tenant).encode(),
                    str(phase).encode(),
                    bytes(original),
                    envelope or b"",
                ):
                    digest.update(len(part).to_bytes(4, "big") + part)
        self.assertEqual(final_inputs.digest(), self.input_hash.digest())
        self.assertEqual(final_acks.digest(), delivered.digest())
        print(
            "BULK WORK EVIDENCE "
            + json.dumps(
                {
                    "counts": counts,
                    "pending": 20000,
                    "originalCommands": 60000,
                    "signedReceipts": 40000,
                    "originalsHash": digest.hexdigest(),
                    "deliveredHash": delivered.hexdigest(),
                    "inputHash": self.input_hash.hexdigest(),
                    "allOriginalBytesPreserved": True,
                    "nativeBrowser": False,
                    "exportedWorkBytes": True,
                    "exportHash": exported.hexdigest(),
                    "exportBytes": written,
                    "ackTrust": self.issuer.trust,
                    "signatures": self.issuer.calls,
                },
                sort_keys=True,
            ),
            flush=True,
        )
