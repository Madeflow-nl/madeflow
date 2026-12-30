"""Entity evidence is atomic; compaction preserves permanent receipts and exact retry."""

from __future__ import annotations

import hashlib
import json
import os
import unittest
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from tests.offline_proof.admission_fixture import (
    ADMISSION_SCHEMA,
    EXTENDED_SCHEMA,
    AdmissionIssuer,
    apply_extended,
    compact_extended,
    issue_registered,
)
from tests.offline_proof.entity_acceptance_fixture import (
    ENTITY_ACCEPTANCE_SCHEMA,
    ENTITY_RECEIPT_SCHEMA,
)
from tests.offline_proof.identity_fixture import IDENTITY_SCHEMA, entity_bytes
from tests.offline_proof.journal_fixture import SCHEMA, connect
from tests.offline_proof.signed_receipt_fixture import SIGNED_SCHEMA, AckIssuer, apply_signed

CUSTOMER = "00000000-0000-4000-8000-000000000001"
CLIENT = "00000000-0000-4000-8000-000000000002"
ORDER = "00000000-0000-4000-8000-000000000003"
ORDER_CLIENT = "00000000-0000-4000-8000-000000000004"


class EntityEvidenceProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.owner, self.observer, self.a, self.b = (
            connect(role) for role in ("postgres", "postgres", "writer_a", "writer_b")
        )
        for db in (self.owner, self.observer, self.a, self.b):
            self.addCleanup(db.close)
        self.owner.execute(
            SCHEMA
            + ADMISSION_SCHEMA
            + SIGNED_SCHEMA
            + IDENTITY_SCHEMA
            + ENTITY_RECEIPT_SCHEMA
            + ENTITY_ACCEPTANCE_SCHEMA
            + EXTENDED_SCHEMA
        )
        self.now = datetime(2026, 11, 5, 12, tzinfo=UTC)
        self.clock(self.now)
        self.issuer = AckIssuer()
        for db in (self.a, self.b):
            issue_registered(
                self.owner, db, AdmissionIssuer(), command_schema="entity-command-proof-v1"
            )
        self.customer: dict[str, Any] = {
            "schema": "entity-command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": CUSTOMER,
            "kind": "customer",
            "client_uuid": CLIENT,
            "name": "Zoë 🥐",
            "email": " MiXeD@example.invalid ",
        }
        self.order = {
            key: value for key, value in self.customer.items() if key not in ("name", "email")
        }
        self.order.update(
            kind="order",
            operation=ORDER,
            client_uuid=ORDER_CLIENT,
            customer_client=CLIENT,
            predecessor=CUSTOMER,
            value=12,
        )

    def clock(self, now: datetime) -> None:
        self.owner.execute("UPDATE proof.admission_clock SET instant=%s", (now,))

    def state(self) -> list[Any]:
        return [
            self.observer.execute(
                sql.SQL("SELECT * FROM proof.{} ORDER BY 1,2").format(sql.Identifier(table))
            ).fetchall()
            for table in (
                "identity_customer",
                "identity_order",
                "identity_map",
                "command_audit",
                "command_receipt",
                "signed_ack",
                "command_intent",
                "extended_evidence",
            )
        ]

    def test_original_utf8_commands_bind_distinct_unbound_client_bases_and_exact_result_mapping(
        self,
    ) -> None:
        for command in (self.customer, self.order):
            accepted = apply_extended(
                self.owner, self.a, command, self.issuer, b"recovery evidence"
            )
            self.assertTrue(accepted["extended_available"])
            evidence = self.owner.execute(
                "SELECT command_body,base_reference,result_reference,attachment,attachment_hash FROM proof.extended_evidence WHERE tenant_id=1 AND operation=%s",
                (command["operation"],),
            ).fetchall()[0]
            self.assertEqual(evidence[0], entity_bytes(command))
            base = {
                "profile": "entity-binding-base-v1",
                "generation": 1,
                "kind": command["kind"],
                "client_uuid": command["client_uuid"],
                "client_state": "unbound",
            }
            if command["kind"] == "order":
                base.update(customer_client=CLIENT, predecessor=CUSTOMER)
            self.assertEqual(evidence[1], base)
            payload = json.loads(json.loads(accepted["ack"])["payload"])
            self.assertEqual(payload["request_hash"], hashlib.sha256(evidence[0]).hexdigest())
            self.assertEqual(evidence[2], payload["result"])
            self.assertEqual(
                evidence[3:], (b"recovery evidence", hashlib.sha256(b"recovery evidence").digest())
            )
        self.assertEqual([len(rows) for rows in self.state()], [1, 1, 2, 2, 2, 2, 1, 2])

    def test_missing_evidence_and_attachment_roll_back_new_customer_and_order_but_keep_predecessor(
        self,
    ) -> None:
        for command in (self.customer, self.order):
            before = self.state()
            with self.assertRaisesRegex(psycopg.Error, "Extended evidence required"):
                apply_signed(self.owner, self.a, command, self.issuer)
            self.assertEqual(before, self.state())
            with self.assertRaisesRegex(ValueError, "Recovery attachment required"):
                apply_extended(self.owner, self.a, command, self.issuer, None)
            self.assertEqual(before, self.state())
            apply_extended(self.owner, self.a, command, self.issuer, b"recovery")

    def test_corrupt_order_evidence_rolls_back_order_mapping_intent_receipt_and_ack(self) -> None:
        apply_extended(self.owner, self.a, self.customer, self.issuer, b"customer recovery")
        base: dict[str, Any] = {
            "profile": "entity-binding-base-v1",
            "generation": 1,
            "kind": "order",
            "client_uuid": ORDER_CLIENT,
            "client_state": "unbound",
            "customer_client": CLIENT,
            "predecessor": CUSTOMER,
        }
        bad_bases = [{**base, key: None} for key in base]
        bad_bases += [
            {key: value for key, value in base.items() if key != missing} for missing in base
        ]
        bad_bases += [
            {**base, "profile": "other"},
            {**base, "client_state": "bound"},
            {**base, "predecessor": ORDER},
            {**base, "extra": 1},
        ]
        changes: list[tuple[str, Any]] = [("base_reference", Jsonb(value)) for value in bad_bases]
        changes += [
            ("command_body", b"other"),
            ("result_reference", Jsonb({})),
            ("accepted_at", self.now + timedelta(microseconds=1)),
            ("attachment_hash", b"wrong"),
            ("attachment", b"changed"),
        ]
        before = self.state()
        for field, value in changes:

            def corrupt(stage: str, column: str = field, changed: Any = value) -> None:
                if stage == "stored":
                    self.owner.execute(
                        sql.SQL(
                            "UPDATE proof.extended_evidence SET {}=%s WHERE tenant_id=1 AND operation=%s"
                        ).format(sql.Identifier(column)),
                        (changed, ORDER),
                    )

            message = (
                "check constraint"
                if field in ("attachment", "attachment_hash")
                else "Extended evidence required"
            )
            with (
                self.subTest(field=field, value=value),
                self.assertRaisesRegex(psycopg.Error, message),
            ):
                apply_extended(
                    self.owner, self.a, self.order, self.issuer, b"order recovery", corrupt
                )
            self.assertEqual(self.state(), before)

    def test_each_entity_retains_evidence_for_its_own_180_days_and_retry_never_rebuilds_it(
        self,
    ) -> None:
        customer = apply_extended(
            self.owner, self.a, self.customer, self.issuer, b"customer recovery"
        )
        foreign = {**self.customer, "tenant": 2, "actor": "writer_b", "workspace": "workspace-b"}
        apply_extended(self.owner, self.b, foreign, self.issuer, b"foreign recovery")
        self.clock(self.now + timedelta(days=1))
        order = apply_extended(self.owner, self.a, self.order, self.issuer, b"order recovery")
        compact_before = self.state()[:-1]
        threshold = self.now + timedelta(days=180)
        self.clock(threshold - timedelta(microseconds=1))
        self.assertEqual(compact_extended(self.owner, self.a), 0)
        self.clock(threshold)
        self.assertEqual(compact_extended(self.owner, self.a), 1)
        self.assertEqual(
            self.owner.execute(
                "SELECT tenant_id,operation FROM proof.extended_evidence ORDER BY 1,2"
            ).fetchall(),
            [(1, UUID(ORDER)), (2, UUID(CUSTOMER))],
        )
        self.assertEqual(self.state()[:-1], compact_before)
        self.assertEqual(compact_extended(self.owner, self.b), 1)
        self.clock(threshold + timedelta(days=1) - timedelta(microseconds=1))
        self.assertEqual(compact_extended(self.owner, self.a), 0)
        self.clock(threshold + timedelta(days=1))
        self.assertEqual(compact_extended(self.owner, self.a), 1)
        self.assertEqual(compact_extended(self.owner, self.a), 0)
        self.assertEqual(self.state()[:-1], compact_before)
        self.owner.execute("DELETE FROM proof.identity_order WHERE tenant_id=1")
        self.owner.execute("DELETE FROM proof.identity_customer WHERE tenant_id=1")
        self.owner.execute("DELETE FROM proof.admission_ticket WHERE tenant_id=1")
        self.owner.execute(
            "UPDATE proof.command_authority SET workspace_open=false WHERE tenant_id=1"
        )
        before = self.state()
        calls = self.issuer.calls
        for command, expected in ((self.customer, customer), (self.order, order)):
            for attachment in (None, b"must not rebuild"):
                result = apply_extended(self.owner, self.a, command, None, attachment)
                self.assertEqual(result, {"ack": expected["ack"], "extended_available": False})
                self.assertEqual(self.state(), before)
        self.assertEqual(self.issuer.calls, calls)
