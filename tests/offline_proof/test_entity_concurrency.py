"""Native command races and controlled-clock expiry after actual PostgreSQL lock waits."""

from __future__ import annotations

import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Event
from typing import Any

import psycopg
from psycopg import sql

from tests.offline_proof.admission_fixture import (
    ADMISSION_SCHEMA,
    AdmissionIssuer,
    issue_registered,
)
from tests.offline_proof.entity_acceptance_fixture import (
    ENTITY_ACCEPTANCE_SCHEMA,
    ENTITY_RECEIPT_SCHEMA,
)
from tests.offline_proof.identity_fixture import IDENTITY_SCHEMA
from tests.offline_proof.journal_fixture import SCHEMA, connect
from tests.offline_proof.signed_receipt_fixture import SIGNED_SCHEMA, AckIssuer, apply_signed

OPERATION = "00000000-0000-4000-8000-000000000001"
CLIENT = "00000000-0000-4000-8000-000000000002"
SECOND = "00000000-0000-4000-8000-000000000003"


class EntityConcurrencyProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.owner, self.other, self.observer, self.a, self.other_actor = (
            connect(role) for role in ("postgres", "postgres", "postgres", "writer_a", "writer_a")
        )
        for db in (self.owner, self.other, self.observer, self.a, self.other_actor):
            self.addCleanup(db.close)
        self.reset()

    def reset(self) -> None:
        self.owner.execute(
            SCHEMA
            + ADMISSION_SCHEMA
            + SIGNED_SCHEMA
            + IDENTITY_SCHEMA
            + ENTITY_RECEIPT_SCHEMA
            + ENTITY_ACCEPTANCE_SCHEMA
        )
        self.now = datetime(2026, 11, 5, 12, tzinfo=UTC)
        self.clock(self.now)
        self.issuer = AckIssuer()
        issue_registered(
            self.owner, self.a, AdmissionIssuer(), command_schema="entity-command-proof-v1"
        )
        self.command: dict[str, Any] = {
            "schema": "entity-command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": OPERATION,
            "kind": "customer",
            "client_uuid": CLIENT,
            "name": "Customer",
            "email": "race@example.invalid",
        }

    def clock(self, instant: datetime) -> None:
        self.observer.execute("UPDATE proof.admission_clock SET instant=%s", (instant,))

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
            )
        ]

    def wait_blocked(self, waiter: int, blocker: int, locktype: str) -> None:
        limit = time.monotonic() + 2
        while time.monotonic() < limit:
            blocked = self.observer.execute("SELECT pg_blocking_pids(%s)", (waiter,)).fetchall()[0][
                0
            ]
            if blocker in blocked:
                locks = self.observer.execute(
                    "SELECT locktype FROM pg_locks WHERE pid=%s AND NOT granted", (waiter,)
                ).fetchall()
                self.assertIn((locktype,), locks)
                return
            time.sleep(0.01)
        self.fail("Expected actual independent PostgreSQL lock wait")

    def test_simultaneous_retries_keep_one_mapping_receipt_and_original_signed_bytes(self) -> None:
        variants: list[tuple[dict[str, Any], str | None]] = [
            ({}, None),
            ({"name": "Changed"}, "Changed retry"),
            ({"operation": SECOND}, "Client identity already bound"),
        ]
        for change, message in variants:
            self.reset()
            started, release = Event(), Event()
            before = self.state()

            def hold(
                stage: str,
                ready: Event = started,
                gate: Event = release,
                snapshot: list[Any] = before,
            ) -> None:
                if stage == "stored":
                    self.assertEqual(self.state(), snapshot)
                    ready.set()
                    if not gate.wait(timeout=5):
                        raise RuntimeError("Proof barrier timed out")

            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(
                    apply_signed, self.owner, self.a, self.command, self.issuer, hold
                )
                try:
                    self.assertTrue(started.wait(timeout=2))
                    follower = pool.submit(
                        apply_signed, self.other, self.other_actor, {**self.command, **change}, None
                    )
                    self.wait_blocked(
                        self.other.info.backend_pid, self.owner.info.backend_pid, "transactionid"
                    )
                    self.assertEqual(self.state(), before)
                finally:
                    release.set()
                original = first.result(timeout=3)
                if message is None:
                    self.assertEqual(follower.result(timeout=3), original)
                else:
                    with self.assertRaisesRegex(psycopg.Error, message):
                        follower.result(timeout=3)
            self.assertEqual([len(rows) for rows in self.state()], [1, 0, 1, 1, 1, 1, 0])
            self.assertEqual(self.issuer.calls, 1)
            self.assertEqual(apply_signed(self.owner, self.a, self.command, None), original)

    def test_rolled_back_first_signer_leaves_waiter_as_the_only_committed_acceptance(self) -> None:
        started, release = Event(), Event()
        before = self.state()
        other_issuer = AckIssuer()

        def fail_after_stored(stage: str) -> None:
            if stage == "stored":
                self.assertEqual(self.state(), before)
                started.set()
                if not release.wait(timeout=5):
                    raise RuntimeError("Proof barrier timed out")
                raise RuntimeError("Winner rolls back")

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(
                apply_signed, self.owner, self.a, self.command, self.issuer, fail_after_stored
            )
            try:
                self.assertTrue(started.wait(timeout=2))
                follower = pool.submit(
                    apply_signed, self.other, self.other_actor, self.command, other_issuer
                )
                self.wait_blocked(
                    self.other.info.backend_pid, self.owner.info.backend_pid, "transactionid"
                )
            finally:
                release.set()
            with self.assertRaisesRegex(RuntimeError, "Winner rolls back"):
                first.result(timeout=3)
            accepted = follower.result(timeout=3)
        self.assertEqual([len(rows) for rows in self.state()], [1, 0, 1, 1, 1, 1, 0])
        self.assertEqual(
            (self.issuer.calls, other_issuer.calls), (1, 1)
        )  # First signature was rolled back.
        self.assertEqual(self.state()[5][0][2], accepted)
        self.assertEqual(apply_signed(self.owner, self.a, self.command, None), accepted)

    def test_session_and_admission_expiry_after_advisory_and_unique_index_wait_roll_back(
        self,
    ) -> None:
        for boundary in ("session", "admission"):
            for lock in ("advisory", "unique"):
                with self.subTest(boundary=boundary, lock=lock):
                    self.reset()
                    deadline = self.now + (
                        timedelta(seconds=1) if boundary == "session" else timedelta(days=30)
                    )
                    if boundary == "session":
                        self.owner.execute(
                            "UPDATE proof.command_authority SET session_expires=%s WHERE tenant_id=1",
                            (deadline,),
                        )
                    self.clock(deadline - timedelta(microseconds=1))
                    before = self.state()
                    blocker_row = None
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        with self.other.transaction():
                            if lock == "advisory":
                                self.other.execute(
                                    "SELECT pg_advisory_xact_lock(hashtextextended('1:'||%s,0))",
                                    (CLIENT,),
                                )
                            else:
                                blocker_row = self.other.execute(
                                    "INSERT INTO proof.identity_customer(tenant_id,name,email) VALUES (1,'Existing winner','race@example.invalid') RETURNING *"
                                ).fetchone()
                            pending = pool.submit(
                                apply_signed, self.owner, self.a, self.command, self.issuer
                            )
                            self.wait_blocked(
                                self.owner.info.backend_pid,
                                self.other.info.backend_pid,
                                "advisory" if lock == "advisory" else "transactionid",
                            )
                            self.assertEqual(self.state(), before)
                            self.assertEqual(
                                self.observer.execute(
                                    "SELECT proof.server_time()<%s", (deadline,)
                                ).fetchone(),
                                (True,),
                            )
                            self.clock(deadline)
                            self.assertEqual(
                                self.observer.execute(
                                    "SELECT proof.server_time()<%s", (deadline,)
                                ).fetchone(),
                                (False,),
                            )
                        with self.assertRaisesRegex(psycopg.Error, "Expired entity admission"):
                            pending.result(timeout=3)
                    after = self.state()
                    self.assertEqual(after[1:], before[1:])
                    if lock == "advisory":
                        self.assertEqual(after, before)
                    else:
                        self.assertIsNotNone(blocker_row)
                        self.assertEqual(after[0], [blocker_row])
                    self.assertEqual(self.issuer.calls, 0)

    def order_command(self) -> dict[str, Any]:
        command = {
            key: value for key, value in self.command.items() if key not in ("name", "email")
        }
        command.update(
            kind="order",
            operation=SECOND,
            client_uuid="00000000-0000-4000-8000-000000000004",
            customer_client=CLIENT,
            predecessor=OPERATION,
            value=12,
        )
        return command

    def test_waiting_order_sees_customer_receipt_committed_after_its_outer_query_started(
        self,
    ) -> None:
        order = self.order_command()
        started, release = Event(), Event()
        before = self.state()

        def hold_customer(stage: str) -> None:
            if stage == "stored":
                self.assertEqual(self.state(), before)
                started.set()
                if not release.wait(timeout=5):
                    raise RuntimeError("Proof barrier timed out")

        with ThreadPoolExecutor(max_workers=2) as pool:
            customer = pool.submit(
                apply_signed, self.owner, self.a, self.command, self.issuer, hold_customer
            )
            try:
                self.assertTrue(started.wait(timeout=2))
                waiting_order = pool.submit(
                    apply_signed, self.other, self.other_actor, order, self.issuer
                )
                self.wait_blocked(
                    self.other.info.backend_pid, self.owner.info.backend_pid, "transactionid"
                )
                self.assertEqual(self.state(), before)
            finally:
                release.set()
            customer.result(timeout=3)
            accepted = waiting_order.result(timeout=3)
        self.assertEqual([len(rows) for rows in self.state()], [1, 1, 2, 2, 2, 2, 1])
        self.assertEqual(self.issuer.calls, 2)
        before = self.state()
        self.assertEqual(apply_signed(self.owner, self.a, order, None), accepted)
        self.assertEqual(self.state(), before)

    def test_order_fk_wait_rechecks_session_and_admission_without_changing_customer_evidence(
        self,
    ) -> None:
        for boundary in ("session", "admission"):
            with self.subTest(boundary=boundary):
                self.reset()
                apply_signed(self.owner, self.a, self.command, self.issuer)
                order = self.order_command()
                deadline = self.now + (
                    timedelta(seconds=1) if boundary == "session" else timedelta(days=30)
                )
                if boundary == "session":
                    self.owner.execute(
                        "UPDATE proof.command_authority SET session_expires=%s WHERE tenant_id=1",
                        (deadline,),
                    )
                self.clock(deadline - timedelta(microseconds=1))
                before = self.state()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    with self.other.transaction():
                        self.other.execute(
                            "SELECT id FROM proof.identity_customer WHERE tenant_id=1 FOR UPDATE"
                        ).fetchall()
                        pending = pool.submit(apply_signed, self.owner, self.a, order, self.issuer)
                        self.wait_blocked(
                            self.owner.info.backend_pid,
                            self.other.info.backend_pid,
                            "transactionid",
                        )
                        self.assertEqual(self.state(), before)
                        self.assertEqual(
                            self.observer.execute(
                                "SELECT proof.server_time()<%s", (deadline,)
                            ).fetchone(),
                            (True,),
                        )
                        self.clock(deadline)
                        self.assertEqual(
                            self.observer.execute(
                                "SELECT proof.server_time()<%s", (deadline,)
                            ).fetchone(),
                            (False,),
                        )
                    with self.assertRaisesRegex(psycopg.Error, "Expired entity admission"):
                        pending.result(timeout=3)
                self.assertEqual(self.state(), before)
                self.assertEqual(self.issuer.calls, 1)
