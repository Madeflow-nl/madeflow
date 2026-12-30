"""Mandatory signed receipts in the same real transaction as their mutation."""

from __future__ import annotations

import hashlib
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import Any, cast
from unittest.mock import patch

import cryptography
import psycopg
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from psycopg import sql
from psycopg.types.json import Jsonb

from tests.offline_proof.admission_fixture import (
    ADMISSION_SCHEMA,
    DURATION,
    EXTENDED_SCHEMA,
    AdmissionIssuer,
    apply_extended,
    compact_extended,
    issue_registered,
    verify_admission,
)
from tests.offline_proof.command_fixture import COMMAND_SCHEMA
from tests.offline_proof.journal_fixture import SCHEMA, connect
from tests.offline_proof.signed_receipt_fixture import (
    SIGNED_SCHEMA,
    AckIssuer,
    apply_signed,
    encode,
)


class SignedReceiptProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.owner, self.observer = self.connection("postgres"), self.connection("postgres")
        self.owner.execute(SCHEMA + COMMAND_SCHEMA + SIGNED_SCHEMA)
        self.a, self.b = self.connection("writer_a"), self.connection("writer_b")
        self.a.execute("INSERT INTO proof.parent(id,tenant_id,value) VALUES (1,1,10)")
        self.command: dict[str, Any] = {
            "schema": "command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": "00000000-0000-4000-8000-000000000001",
            "object_id": 1,
            "base_revision": 0,
            "value": 12,
            "effect": True,
        }
        self.issuer = AckIssuer()

    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        db = connect(role)
        self.addCleanup(db.close)
        return db

    def state(self) -> list[Any]:
        return [
            self.observer.execute(
                sql.SQL("SELECT * FROM proof.{} ORDER BY 1,2").format(sql.Identifier(table))
            ).fetchall()
            for table in [
                "parent",
                "journal",
                "command_receipt",
                "command_audit",
                "command_intent",
                "signed_ack",
            ]
        ]

    def test_native_signature_and_cached_retry_without_signer_export_only_public_fixture(
        self,
    ) -> None:
        result = apply_signed(self.owner, self.a, self.command, self.issuer)
        envelope = json.loads(result)
        payload = json.loads(envelope["payload"])
        stored_receipt = json.loads(
            self.owner.execute("SELECT result FROM proof.command_receipt").fetchall()[0][0]
        )
        self.assertEqual(
            payload,
            {
                **stored_receipt,
                "protocol_version": 1,
                "kind": "ack",
                "issuer": self.issuer.trust["issuer"],
                "kid": self.issuer.trust["kid"],
                "algorithm": "ES256",
                "audience": "backoffice-offline",
            },
        )
        self.assertEqual(
            (payload["kind"], payload["audience"], envelope["alg"]),
            ("ack", "backoffice-offline", "ES256"),
        )
        self.assertEqual(payload["result"], {"object_id": 1, "revision": 1, "value": 12})
        public = cast(
            ec.EllipticCurvePublicKey,
            serialization.load_der_public_key(bytes.fromhex(self.issuer.trust["spki"])),
        )
        raw = bytes.fromhex(envelope["signature"])
        self.assertEqual(len(raw), 64)
        public.verify(
            utils.encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:])),
            envelope["payload"].encode(),
            ec.ECDSA(hashes.SHA256()),
        )
        before = self.state()
        self.assertEqual(apply_signed(self.owner, self.a, self.command, None), result)
        self.owner.execute("UPDATE proof.command_authority SET allowed=false WHERE tenant_id=1")
        with self.assertRaisesRegex(psycopg.Error, "Current authority rejected"):
            apply_signed(self.owner, self.a, self.command, None)
        self.owner.execute("UPDATE proof.command_authority SET allowed=true WHERE tenant_id=1")
        with self.assertRaisesRegex(psycopg.Error, "Changed retry"):
            apply_signed(self.owner, self.a, {**self.command, "value": 13}, None)
        replacement = AckIssuer()
        self.assertEqual(apply_signed(self.owner, self.a, self.command, replacement), result)
        self.assertEqual((self.issuer.calls, replacement.calls), (1, 0))
        self.assertEqual(before, self.state())
        self.assertEqual([len(rows) for rows in before], [1, 2, 1, 1, 1, 1])
        self.assertEqual(self.owner.execute("SELECT session_user").fetchone(), ("postgres",))
        print(
            "C14B_PUBLIC_FIXTURE",
            json.dumps(
                {
                    "cryptography": cryptography.__version__,
                    "trust": self.issuer.trust,
                    "command": self.command,
                    "envelope": envelope,
                }
            ),
            flush=True,
        )

    def test_raw_writer_cannot_commit_an_unsigned_receipt_or_insert_an_ack(self) -> None:
        before = self.state()
        self.a.execute("BEGIN")
        self.a.execute("SELECT proof.apply_command(%s)", (Jsonb(self.command),))
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.a.commit()
        self.assertEqual(before, self.state())
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.a.execute(
                "INSERT INTO proof.signed_ack VALUES (1,%s,%s)",
                (self.command["operation"], b"forged"),
            )
        self.assertEqual(before, self.state())

    def test_missing_signer_and_failures_before_and_after_ack_roll_back_every_write_and_role(
        self,
    ) -> None:
        before = self.state()
        with self.assertRaisesRegex(ValueError, "Signer required"):
            apply_signed(self.owner, self.a, self.command, None)
        with patch.object(self.issuer, "issue", side_effect=RuntimeError("signer unavailable")):
            with self.assertRaisesRegex(RuntimeError, "signer unavailable"):
                apply_signed(self.owner, self.a, self.command, self.issuer)
        self.assertEqual(before, self.state())
        for point in ("mutation", "signed", "stored"):

            def fail(stage: str, target: str = point) -> None:
                if stage == target:
                    raise RuntimeError("synthetic failure")

            with (
                self.subTest(point=point),
                self.assertRaisesRegex(RuntimeError, "synthetic failure"),
            ):
                apply_signed(self.owner, self.a, self.command, self.issuer, hook=fail)
            self.assertEqual(before, self.state())
            self.assertEqual(self.owner.execute("SELECT session_user").fetchone(), ("postgres",))
        self.owner.execute(
            "ALTER TABLE proof.signed_ack ADD CONSTRAINT reject_ack CHECK (octet_length(envelope)=0)"
        )
        with self.assertRaises(psycopg.errors.CheckViolation):
            apply_signed(self.owner, self.a, self.command, self.issuer)
        self.assertEqual(before, self.state())
        self.assertEqual(self.owner.execute("SELECT session_user").fetchone(), ("postgres",))

    def test_principal_comes_from_authenticated_writer_and_command_copy_precedes_network_work(
        self,
    ) -> None:
        before = self.state()
        with self.assertRaises(psycopg.Error):
            apply_signed(self.owner, self.b, self.command, self.issuer)
        with self.assertRaises(ValueError):
            apply_signed(self.a, self.a, self.command, self.issuer)
        with self.assertRaises(ValueError):
            apply_signed(self.owner, self.owner, self.command, self.issuer)
        self.assertEqual(before, self.state())
        original = dict(self.command)

        def mutate(stage: str) -> None:
            if stage == "principal":
                self.command["value"] = 99

        accepted = apply_signed(self.owner, self.a, self.command, self.issuer, hook=mutate)
        payload = json.loads(json.loads(accepted)["payload"])
        self.assertEqual(payload["result"]["value"], 12)
        self.assertEqual(apply_signed(self.owner, self.a, original, None), accepted)

    def test_two_handlers_wait_on_each_successor_and_return_one_persisted_signature(self) -> None:
        # Twee onafhankelijke acceptatierondes; dezelfde lock/commitgrens voor A en B.
        owner2, actor2 = self.connection("postgres"), self.connection("writer_a")
        commands = [
            self.command,
            {
                **self.command,
                "operation": "00000000-0000-4000-8000-000000000002",
                "base_revision": 1,
                "value": 15,
            },
        ]
        for revision, command in enumerate(commands, 1):
            started, release = Event(), Event()
            before = self.state()

            def hold(stage: str, ready: Event = started, gate: Event = release) -> None:
                if stage == "mutation":
                    ready.set()
                    if not gate.wait(timeout=5):
                        raise RuntimeError("Proof barrier timed out")

            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(apply_signed, self.owner, self.a, command, self.issuer, hold)
                try:
                    self.assertTrue(started.wait(timeout=2))
                    second = pool.submit(apply_signed, owner2, actor2, command, self.issuer)
                    limit = time.monotonic() + 2
                    blocked = False
                    while time.monotonic() < limit:
                        row = self.observer.execute(
                            "SELECT pg_blocking_pids(%s)", (owner2.info.backend_pid,)
                        ).fetchone()
                        if row and self.owner.info.backend_pid in row[0]:
                            blocked = True
                            break
                        time.sleep(0.01)
                    self.assertTrue(blocked)
                    self.assertIn(
                        ("transactionid",),
                        self.observer.execute(
                            "SELECT locktype FROM pg_locks WHERE pid=%s AND NOT granted",
                            (owner2.info.backend_pid,),
                        ).fetchall(),
                    )
                    self.assertEqual(self.state(), before)
                finally:
                    release.set()
                original = first.result(timeout=3)
                self.assertEqual(original, second.result(timeout=3))
            self.assertEqual(self.issuer.calls, revision)
            self.assertEqual(
                [len(rows) for rows in self.state()],
                [1, revision + 1, revision, revision, revision, revision],
            )
            self.assertEqual(
                json.loads(json.loads(original)["payload"])["result"],
                {"object_id": 1, "revision": revision, "value": command["value"]},
            )
            self.assertEqual(apply_signed(self.owner, actor2, command, None), original)
        self.assertEqual(
            self.observer.execute("SELECT value,revision FROM proof.parent").fetchall(), [(15, 2)]
        )

    def test_deferred_commit_failure_rolls_back_even_after_ack_insert(self) -> None:
        before = self.state()
        self.owner.execute(
            "ALTER TABLE proof.signed_ack ADD CONSTRAINT no_duplicate_envelope UNIQUE(envelope) DEFERRABLE INITIALLY DEFERRED"
        )

        def duplicate(stage: str) -> None:
            if stage == "stored":
                self.owner.execute(
                    "INSERT INTO proof.signed_ack SELECT tenant_id,'00000000-0000-4000-8000-000000000002',envelope FROM proof.signed_ack"
                )

        with self.assertRaises(psycopg.errors.UniqueViolation):
            apply_signed(self.owner, self.a, self.command, self.issuer, hook=duplicate)
        self.assertEqual(before, self.state())
        self.assertEqual(self.owner.execute("SELECT session_user").fetchone(), ("postgres",))

    def test_non_autocommit_connections_cannot_return_before_a_hidden_outer_commit(self) -> None:
        before = self.state()
        for db in (self.owner, self.a):
            db.autocommit = False
            returned, error = False, ""
            try:
                apply_signed(self.owner, self.a, self.command, self.issuer)
                returned = True
            except ValueError as caught:
                error = str(caught)
            finally:
                db.rollback()
                db.autocommit = True
            self.assertFalse(returned, "A signed result escaped without an independent commit")
            self.assertIn("Autocommit", error)
            self.assertEqual(self.issuer.calls, 0)
            self.assertEqual(before, self.state())


class AdmissionTicketProof(unittest.TestCase):
    """Signed admission is a separate protocol, not access or command acceptance."""

    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.issuer = AdmissionIssuer()
        self.context: dict[str, Any] = {
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
        }
        self.now = 1793793600000

    def test_admission_is_exactly_thirty_elapsed_days_with_strict_boundaries(self) -> None:
        ticket = self.issuer.issue(self.context, 1, self.now)
        for at in [self.now, self.now + DURATION - 1000, self.now + DURATION - 1]:
            payload = verify_admission(ticket, self.issuer.trust, self.context, at)
            self.assertEqual(payload["expires_at"], self.now + 30 * 86400 * 1000)
            self.assertEqual(
                (payload["kind"], payload["command_schema"]), ("admission", "command-proof-v1")
            )
        for at in [self.now - 1, self.now + DURATION, self.now + DURATION + 1000]:
            with self.assertRaises(ValueError):
                verify_admission(ticket, self.issuer.trust, self.context, at)
        invalid_times: list[Any] = [True, -1, self.now + 0.1, 9007199254740992]
        for at in invalid_times:
            with self.assertRaises(ValueError):
                verify_admission(ticket, self.issuer.trust, self.context, at)

    def test_valid_signatures_cannot_change_kind_scope_schema_or_thirty_day_rule(self) -> None:
        ticket = self.issuer.issue(self.context, 1, self.now)
        payload = json.loads(json.loads(ticket)["payload"])
        changes: list[dict[str, Any]] = [
            {"kind": "lease"},
            {"kind": "ack"},
            {"schema": "other"},
            {"protocol_version": True},
            {"algorithm": "none"},
            {"audience": "other"},
            {"issuer": "other"},
            {"kid": "other"},
            {"tenant": 2},
            {"actor": "writer_b"},
            {"workspace": "other"},
            {"generation": 2},
            {"epoch": 0},
            {"epoch": True},
            {"command_schema": "other"},
            {"extra": True},
            {"issued_at": self.now + 1},
            {"expires_at": payload["expires_at"] + 1},
        ]
        texts = [json.dumps({**payload, **change}) for change in changes]
        for key in payload:
            texts.append(json.dumps({k: v for k, v in payload.items() if k != key}))
        original = json.loads(ticket)["payload"]
        texts += [
            "null",
            "[]",
            "{",
            original.replace("{", '{"tenant":1,'),
            original.replace("{", '{"\\u0074enant":1,'),
            original.replace('"epoch":1', '"epoch":1.0000000000000001'),
            original.replace('"epoch":1', '"epoch":1e0'),
        ]
        for text in texts:
            with self.subTest(text=text[:60]), self.assertRaises(ValueError):
                verify_admission(self.issuer._sign(text), self.issuer.trust, self.context, self.now)
        self.assertEqual(
            verify_admission(ticket, self.issuer.trust, self.context, self.now), payload
        )

    def test_signature_envelope_trust_and_issuance_inputs_fail_closed(self) -> None:
        good = self.issuer.issue(self.context, 1, self.now)
        envelope = json.loads(good)
        variants = [
            {**envelope, "alg": "none"},
            {**envelope, "kid": "other"},
            {**envelope, "extra": True},
            {**envelope, "signature": "00" * 64},
            {**envelope, "signature": envelope["signature"][:-2]},
            {**envelope, "payload": envelope["payload"] + " "},
        ]
        for packet in [
            *(encode(v) for v in variants),
            b"{}",
            b"[]",
            b" " * 4097,
            good.replace(b"{", b'{"alg":"ES256",', 1),
        ]:
            with self.assertRaises(ValueError):
                verify_admission(packet, self.issuer.trust, self.context, self.now)
        for trust in [
            AdmissionIssuer().trust,
            {**self.issuer.trust, "spki": "00"},
            {**self.issuer.trust, "private": "forbidden"},
        ]:
            with self.assertRaises(ValueError):
                verify_admission(good, trust, self.context, self.now)
        for context in [
            {**self.context, "tenant": True},
            {**self.context, "workspace": "é"},
            {**self.context, "extra": True},
            {**self.context, "actor": "other"},
        ]:
            with self.assertRaises(ValueError):
                self.issuer.issue(context, 1, self.now)
        for epoch, issued in [(0, self.now), (True, self.now), (1, True), (1, 9007199254740991)]:
            with self.assertRaises(ValueError):
                self.issuer.issue(self.context, epoch, issued)


class AdmissionRegistryProof(unittest.TestCase):
    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        db = connect(role)
        self.addCleanup(db.close)
        return db

    def state(self) -> list[Any]:
        return [
            self.observer.execute(
                sql.SQL("SELECT * FROM proof.{} ORDER BY 1,2").format(sql.Identifier(table))
            ).fetchall()
            for table in [
                "parent",
                "journal",
                "command_receipt",
                "command_audit",
                "command_intent",
                "signed_ack",
            ]
        ]

    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.owner, self.observer = self.connection("postgres"), self.connection("postgres")
        self.a = self.connection("writer_a")
        self.issuer, self.admission = AckIssuer(), AdmissionIssuer()
        self.now = datetime(2026, 11, 4, tzinfo=UTC)
        self.reset()

    def reset(self) -> None:
        self.owner.execute(SCHEMA + ADMISSION_SCHEMA + SIGNED_SCHEMA)
        self.a.execute("INSERT INTO proof.parent(id,tenant_id,value) VALUES (1,1,10)")
        self.clock(self.now)
        self.command: dict[str, Any] = {
            "schema": "command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": "00000000-0000-4000-8000-000000000001",
            "object_id": 1,
            "base_revision": 0,
            "value": 12,
            "effect": True,
        }

    def clock(self, instant: datetime) -> None:
        self.observer.execute("UPDATE proof.admission_clock SET instant=%s", (instant,))

    def registry(self) -> list[Any]:
        return [
            self.owner.execute(
                "SELECT * FROM proof.admission_ticket ORDER BY tenant_id,epoch"
            ).fetchall(),
            self.owner.execute("SELECT * FROM proof.admission_head ORDER BY tenant_id").fetchall(),
        ]

    def test_exact_thirty_day_boundary_and_older_epoch_survives_new_issue(self) -> None:
        for micros in [-1000000, -1, 0, 1, 1000000]:
            self.reset()
            issue_registered(self.owner, self.a, self.admission)
            self.clock(self.now + timedelta(days=30, microseconds=micros))
            before = self.state()
            if micros < 0:
                apply_signed(self.owner, self.a, self.command, self.issuer)
            else:
                with self.assertRaisesRegex(psycopg.Error, "Expired or stale command"):
                    apply_signed(self.owner, self.a, self.command, self.issuer)
                self.assertEqual(before, self.state())
        self.reset()
        older = issue_registered(self.owner, self.a, self.admission)
        self.clock(self.now + timedelta(days=1))
        newer = issue_registered(self.owner, self.a, self.admission)
        newer_payload = json.loads(json.loads(newer)["payload"])
        self.assertEqual(newer_payload["epoch"], 2)
        new_command = {
            **self.command,
            "epoch": 2,
            "base_revision": 1,
            "operation": "00000000-0000-4000-8000-000000000002",
            "value": 15,
        }
        for command in [self.command, new_command]:
            apply_signed(self.owner, self.a, command, self.issuer)
        self.assertEqual(
            self.owner.execute("SELECT value,revision FROM proof.parent").fetchone(), (15, 2)
        )
        context = {key: self.command[key] for key in ["tenant", "actor", "workspace", "generation"]}
        now = newer_payload["issued_at"]
        for ticket, command in [(older, self.command), (newer, new_command)]:
            self.assertEqual(
                self.owner.execute(
                    "SELECT ticket FROM proof.admission_ticket WHERE tenant_id=1 AND epoch=%s",
                    (command["epoch"],),
                ).fetchall(),
                [(ticket,)],
            )
            self.assertEqual(
                verify_admission(ticket, self.admission.trust, context, now)["epoch"],
                command["epoch"],
            )
            self.assertEqual(
                self.owner.execute(
                    "SELECT request_hash=sha256(proof.command_bytes(%s)) FROM proof.command_receipt WHERE tenant_id=1 AND operation=%s",
                    (Jsonb(command), command["operation"]),
                ).fetchall(),
                [(True,)],
            )
        print(
            "C14C_PUBLIC_FIXTURE",
            encode(
                {
                    "cryptography": cryptography.__version__,
                    "trust": self.admission.trust,
                    "context": context,
                    "now": now,
                    "tickets": [older.hex(), newer.hex()],
                    "commands": [self.command, new_command],
                }
            ).decode("ascii"),
            flush=True,
        )

    def test_scalar_successor_keeps_epoch_and_exports_original_receipts(self) -> None:
        # Eén acceptatieketen met volledige voor/na-staat; bewust één samenhangende proef.
        ticket = issue_registered(self.owner, self.a, self.admission)
        registry = self.registry()
        self.assertEqual(len(registry[0]), 1)
        admission = registry[0][0]
        self.assertEqual(admission[:6], (1, 1, "writer_a", "workspace-a", 1, "command-proof-v1"))
        self.assertEqual((admission[8], admission[9]), (ticket, self.admission.trust))
        successor = {
            **self.command,
            "operation": "00000000-0000-4000-8000-000000000002",
            "base_revision": 1,
            "value": 15,
        }
        before = self.state()
        with self.assertRaisesRegex(psycopg.Error, "Expired or stale command"):
            apply_signed(self.owner, self.a, successor, self.issuer)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.issuer.calls, 0)
        commands = [self.command, successor]
        envelopes = [apply_signed(self.owner, self.a, c, self.issuer) for c in commands]
        accepted = self.state()
        self.assertEqual([len(rows) for rows in accepted], [1, 3, 2, 2, 2, 2])
        self.assertEqual(
            self.observer.execute("SELECT value,revision FROM proof.parent").fetchall(),
            [(15, 2)],
        )
        self.assertEqual(
            self.observer.execute(
                "SELECT state FROM proof.command_intent ORDER BY operation"
            ).fetchall(),
            [("blocked",), ("blocked",)],
        )
        retry = self.connection("writer_a")
        command_hex: list[str] = []
        for command, envelope in zip(commands, envelopes, strict=True):
            self.assertEqual(apply_signed(self.owner, retry, command, None), envelope)
            for change in [{"value": 99}, {"base_revision": 7}, {"epoch": 2}]:
                with self.assertRaisesRegex(psycopg.Error, "Changed retry"):
                    apply_signed(self.owner, retry, {**command, **change}, None)
                self.assertEqual(self.state(), accepted)
            row = self.owner.execute(
                "SELECT proof.command_bytes(%s),r.request_hash,s.envelope "
                "FROM proof.command_receipt r JOIN proof.signed_ack s USING(tenant_id,operation) "
                "WHERE r.tenant_id=1 AND r.operation=%s",
                (Jsonb(command), command["operation"]),
            ).fetchone()
            canonical = b"command-json-ascii-v1\n" + encode(command)
            self.assertEqual(row, (canonical, hashlib.sha256(canonical).digest(), envelope))
            assert row is not None
            command_hex.append(row[0].hex())
        self.assertEqual(self.state(), accepted)
        self.assertEqual(self.registry(), registry)
        self.assertEqual(self.issuer.calls, 2)
        self.assertEqual(self.owner.execute("SELECT session_user").fetchone(), ("postgres",))
        print(
            "C15D_PUBLIC_FIXTURE",
            encode(
                {
                    "cryptography": cryptography.__version__,
                    "trust": self.issuer.trust,
                    "context": {
                        key: self.command[key]
                        for key in ["tenant", "actor", "workspace", "generation"]
                    },
                    "admission_trust": admission[9],
                    "ticket": admission[8].hex(),
                    "now": admission[6],
                    "commands": commands,
                    "command_hex": command_hex,
                    "envelopes": [envelope.hex() for envelope in envelopes],
                }
            ).decode("ascii"),
            flush=True,
        )

    def test_known_ack_survives_registry_loss_but_unknown_old_work_and_current_authority_fail(
        self,
    ) -> None:
        issue_registered(self.owner, self.a, self.admission)
        saved = apply_signed(self.owner, self.a, self.command, self.issuer)
        self.clock(self.now + timedelta(days=31))
        issue_registered(self.owner, self.a, self.admission)
        with self.assertRaisesRegex(psycopg.Error, "Expired or stale command"):
            apply_signed(
                self.owner,
                self.a,
                {
                    **self.command,
                    "base_revision": 1,
                    "operation": "00000000-0000-4000-8000-000000000002",
                },
                self.issuer,
            )
        self.owner.execute("DELETE FROM proof.admission_ticket")
        newer = issue_registered(self.owner, self.a, self.admission)
        self.assertEqual(json.loads(json.loads(newer)["payload"])["epoch"], 3)
        self.a.execute("DELETE FROM proof.parent")
        self.owner.execute(
            "UPDATE proof.command_authority SET workspace_open=false WHERE tenant_id=1"
        )
        before = self.state()
        self.assertEqual(apply_signed(self.owner, self.a, self.command, None), saved)
        self.assertEqual(before, self.state())
        changes: list[tuple[str, Any]] = [
            ("allowed", False),
            ("generation", 2),
            ("session_expires", datetime(2000, 1, 1, tzinfo=UTC)),
        ]
        for column, value in changes:
            self.owner.execute(
                sql.SQL("UPDATE proof.command_authority SET {}=%s WHERE tenant_id=1").format(
                    sql.Identifier(column)
                ),
                (value,),
            )
            with self.assertRaisesRegex(psycopg.Error, "Current authority rejected"):
                apply_signed(self.owner, self.a, self.command, None)
            self.owner.execute(
                "UPDATE proof.command_authority SET allowed=true,generation=1,session_expires='2100-01-01' WHERE tenant_id=1"
            )
        with self.assertRaisesRegex(psycopg.Error, "Changed retry"):
            apply_signed(self.owner, self.a, {**self.command, "epoch": 3}, None)

    def test_issue_rollback_exact_signed_binding_counter_loss_exhaustion_and_writer_guards(
        self,
    ) -> None:
        original = self.admission.issue
        before = self.registry()
        for epoch_delta, time_delta in [(1, 0), (0, -1000)]:

            def wrong(
                context: dict[str, Any],
                epoch: int,
                issued: int,
                epoch_change: int = epoch_delta,
                time_change: int = time_delta,
                *,
                command_schema: str,
            ) -> bytes:
                return original(
                    context,
                    epoch + epoch_change,
                    issued + time_change,
                    command_schema=command_schema,
                )

            with (
                patch.object(self.admission, "issue", side_effect=wrong),
                self.assertRaises(ValueError),
            ):
                issue_registered(self.owner, self.a, self.admission)
            self.assertEqual(before, self.registry())
        with (
            patch.object(self.admission, "issue", side_effect=RuntimeError("signer unavailable")),
            self.assertRaises(RuntimeError),
        ):
            issue_registered(self.owner, self.a, self.admission)
        self.assertEqual(before, self.registry())
        for table in ["admission_ticket", "admission_head", "admission_clock"]:
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                self.a.execute(sql.SQL("DELETE FROM proof.{}").format(sql.Identifier(table)))
        for column in ["allowed", "workspace_open"]:
            self.owner.execute(
                sql.SQL("UPDATE proof.command_authority SET {}=false WHERE tenant_id=1").format(
                    sql.Identifier(column)
                )
            )
            with self.assertRaises(ValueError):
                issue_registered(self.owner, self.a, self.admission)
            self.assertEqual(before, self.registry())
            self.owner.execute(
                sql.SQL("UPDATE proof.command_authority SET {}=true WHERE tenant_id=1").format(
                    sql.Identifier(column)
                )
            )
        self.owner.execute("DELETE FROM proof.admission_head WHERE tenant_id=1")
        with self.assertRaises(ValueError):
            issue_registered(self.owner, self.a, self.admission)
        self.owner.execute("INSERT INTO proof.admission_head VALUES (1,999999999)")
        ticket = issue_registered(self.owner, self.a, self.admission)
        self.assertEqual(json.loads(json.loads(ticket)["payload"])["epoch"], 999999999)
        before = self.registry()
        with self.assertRaises(ValueError):
            issue_registered(self.owner, self.a, self.admission)
        self.assertEqual(before, self.registry())
        self.owner.execute("DELETE FROM proof.admission_clock")
        with self.assertRaises(psycopg.errors.NoDataFound):
            apply_signed(self.owner, self.a, self.command, self.issuer)

    def test_post_lock_deadline_and_session_submillisecond_issue_are_not_rounded(self) -> None:
        issue_registered(self.owner, self.a, self.admission)
        deadline = self.now + timedelta(days=30)
        self.clock(deadline - timedelta(microseconds=1))
        self.observer.execute("BEGIN")
        self.observer.execute("SELECT * FROM proof.parent WHERE id=1 FOR UPDATE")
        before = self.state()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(apply_signed, self.owner, self.a, self.command, self.issuer)
            try:
                limit = time.monotonic() + 1
                while time.monotonic() < limit:
                    row = self.observer.execute(
                        "SELECT pg_blocking_pids(%s)", (self.owner.info.backend_pid,)
                    ).fetchone()
                    if row and self.observer.info.backend_pid in row[0]:
                        break
                    time.sleep(0.01)
                else:
                    self.fail("Business lock was not actually reached")
                self.clock(deadline)
            finally:
                self.observer.commit()
            with self.assertRaisesRegex(psycopg.Error, "Expired or stale command"):
                future.result(timeout=3)
        self.assertEqual(before, self.state())
        self.clock(self.now + timedelta(microseconds=900))
        self.owner.execute(
            "UPDATE proof.command_authority SET session_expires=%s WHERE tenant_id=1",
            (self.now + timedelta(microseconds=500),),
        )
        before_registry = self.registry()
        with self.assertRaises(ValueError):
            issue_registered(self.owner, self.a, self.admission)
        self.assertEqual(before_registry, self.registry())
        self.owner.execute(
            "UPDATE proof.command_authority SET session_expires='2100-01-01' WHERE tenant_id=1"
        )
        ticket = issue_registered(self.owner, self.a, self.admission)
        self.assertEqual(json.loads(json.loads(ticket)["payload"])["issued_at"], 1793750400000)

    def test_real_concurrent_issue_preserves_unique_monotonic_epochs_and_actual_principal(
        self,
    ) -> None:
        owner2, actor2 = self.connection("postgres"), self.connection("writer_a")
        self.observer.execute("BEGIN")
        self.observer.execute("SELECT * FROM proof.command_authority WHERE tenant_id=1 FOR UPDATE")
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(issue_registered, self.owner, self.a, self.admission)
            second = pool.submit(issue_registered, owner2, actor2, self.admission)
            try:
                limit = time.monotonic() + 1
                while time.monotonic() < limit:
                    blocked = [
                        self.observer.execute(
                            "SELECT pg_blocking_pids(%s)", (db.info.backend_pid,)
                        ).fetchall()[0][0]
                        for db in [self.owner, owner2]
                    ]
                    if all(blocked):
                        break
                    time.sleep(0.01)
                else:
                    self.fail("Both real issue calls must wait")
                self.assertFalse(first.done() or second.done())
            finally:
                self.observer.rollback()
            tickets = [first.result(timeout=3), second.result(timeout=3)]
        self.assertEqual(
            sorted(json.loads(json.loads(t)["payload"])["epoch"] for t in tickets), [1, 2]
        )
        other = issue_registered(self.owner, self.connection("writer_b"), self.admission)
        payload = json.loads(json.loads(other)["payload"])
        self.assertEqual(
            (payload["tenant"], payload["actor"], payload["workspace"]),
            (2, "writer_b", "workspace-b"),
        )


class ExtendedEvidenceProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.owner = connect("postgres")
        self.addCleanup(self.owner.close)
        self.owner.execute(SCHEMA + ADMISSION_SCHEMA + SIGNED_SCHEMA + EXTENDED_SCHEMA)
        self.a, self.b = connect("writer_a"), connect("writer_b")
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        self.now = datetime(2026, 11, 4, tzinfo=UTC)
        self.clock(self.now)
        self.issuer, self.admission = AckIssuer(), AdmissionIssuer()
        self.command: dict[str, Any] = {
            "schema": "command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": "00000000-0000-4000-8000-000000000001",
            "object_id": 1,
            "base_revision": 0,
            "value": 12,
            "effect": True,
        }
        for db, tenant in [(self.a, 1), (self.b, 2)]:
            db.execute(
                "INSERT INTO proof.parent(id,tenant_id,value) VALUES (%s,%s,10)", (tenant, tenant)
            )
            issue_registered(self.owner, db, self.admission)

    def clock(self, instant: datetime) -> None:
        self.owner.execute("UPDATE proof.admission_clock SET instant=%s", (instant,))

    def state(self) -> list[Any]:
        return [
            self.owner.execute(
                sql.SQL("SELECT * FROM proof.{} ORDER BY 1,2").format(sql.Identifier(table))
            ).fetchall()
            for table in [
                "parent",
                "journal",
                "command_receipt",
                "command_audit",
                "command_intent",
                "signed_ack",
                "extended_evidence",
            ]
        ]

    def test_extended_evidence_is_mandatory_and_both_early_and_late_errors_roll_back(self) -> None:
        before = self.state()
        with self.assertRaisesRegex(psycopg.Error, "Extended evidence required"):
            apply_signed(self.owner, self.a, self.command, self.issuer)
        self.assertEqual(before, self.state())

        def fail(stage: str) -> None:
            if stage == "stored":
                raise RuntimeError("after evidence insertion")

        with self.assertRaises(RuntimeError):
            apply_extended(
                self.owner, self.a, self.command, self.issuer, b"synthetic attachment", fail
            )
        self.assertEqual(before, self.state())

        def corrupt(stage: str) -> None:
            if stage == "stored":
                self.owner.execute("UPDATE proof.extended_evidence SET base_reference='{}'")

        with self.assertRaisesRegex(psycopg.Error, "Extended evidence required"):
            apply_extended(
                self.owner, self.a, self.command, self.issuer, b"synthetic attachment", corrupt
            )
        self.assertEqual(before, self.state())
        for missing in [b"", None]:
            with self.assertRaises(ValueError):
                apply_extended(self.owner, self.a, self.command, self.issuer, missing)
            self.assertEqual(before, self.state())
        result = apply_extended(
            self.owner, self.a, self.command, self.issuer, b"synthetic attachment"
        )
        self.assertTrue(result["extended_available"])
        row = self.owner.execute(
            "SELECT command_body,attachment,attachment_hash FROM proof.extended_evidence"
        ).fetchall()[0]
        self.assertEqual(row[0], b"command-json-ascii-v1\n" + encode(self.command))
        self.assertEqual(row[1], b"synthetic attachment")
        self.assertEqual(row[2], hashlib.sha256(row[1]).digest())
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.a.execute("DELETE FROM proof.extended_evidence")
        sizes = self.owner.execute(
            "SELECT octet_length(s.envelope),pg_column_size(r)+pg_column_size(s) FROM proof.command_receipt r JOIN proof.signed_ack s USING(tenant_id,operation) WHERE r.tenant_id=1"
        ).fetchall()[0]
        self.assertGreater(sizes[0], 0)
        self.assertGreater(sizes[1], sizes[0])
        print(
            "C14C RETENTION_BYTES",
            json.dumps(
                {
                    "signed_ack": sizes[0],
                    "compact_composite_rows": sizes[1],
                    "index_wal_excluded": True,
                }
            ),
            flush=True,
        )

    def test_exact_180_day_prune_preserves_other_tenant_and_original_ack_without_reexecution(
        self,
    ) -> None:
        saved = apply_extended(self.owner, self.a, self.command, self.issuer, b"attachment a")
        other = {
            **self.command,
            "tenant": 2,
            "actor": "writer_b",
            "workspace": "workspace-b",
            "object_id": 2,
        }
        apply_extended(self.owner, self.b, other, self.issuer, b"attachment b")
        original_calls = self.issuer.calls
        before = self.state()
        for micros in [-1000000, -1]:
            self.clock(self.now + timedelta(days=180, microseconds=micros))
            self.assertEqual(compact_extended(self.owner, self.a), 0)
            self.assertEqual(before, self.state())
        self.clock(self.now + timedelta(days=180))
        self.assertEqual(compact_extended(self.owner, self.a), 1)
        after = self.state()
        self.assertEqual(before[:-1], after[:-1])
        self.assertEqual(after[-1], [row for row in before[-1] if row[0] == 2])
        self.clock(self.now + timedelta(days=180, microseconds=1))
        self.assertEqual(compact_extended(self.owner, self.a), 0)
        self.assertEqual(after, self.state())
        self.assertEqual(compact_extended(self.owner, self.b), 1)
        self.assertEqual(after[:-1], self.state()[:-1])
        self.assertEqual(self.state()[-1], [])
        after = self.state()
        with self.assertRaisesRegex(psycopg.Error, "Expired or stale command"):
            apply_extended(
                self.owner,
                self.a,
                {
                    **self.command,
                    "operation": "00000000-0000-4000-8000-000000000002",
                    "base_revision": 1,
                },
                self.issuer,
                b"old unknown work",
            )
        self.assertEqual(after, self.state())
        self.a.execute("DELETE FROM proof.parent WHERE id=1")
        self.owner.execute(
            "UPDATE proof.command_authority SET workspace_open=false WHERE tenant_id=1"
        )
        before_retry = self.state()
        retry = apply_extended(self.owner, self.a, self.command, None, None)
        self.assertEqual(retry, {"ack": saved["ack"], "extended_available": False})
        self.assertEqual(before_retry, self.state())
        self.assertEqual(self.issuer.calls, original_calls)
        self.owner.execute("UPDATE proof.command_authority SET allowed=false WHERE tenant_id=1")
        with self.assertRaisesRegex(psycopg.Error, "Current authority rejected"):
            apply_extended(self.owner, self.a, self.command, None, b"not authorized")
        self.assertEqual(before_retry, self.state())
