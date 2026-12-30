"""Synthetic command receipts on independent PostgreSQL transactions."""

from __future__ import annotations

import hashlib
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from tests.offline_proof.command_fixture import COMMAND_SCHEMA, apply_command
from tests.offline_proof.journal_fixture import SCHEMA, connect


class CommandReceiptsProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.admin = self.connection("postgres")
        self.admin.execute(SCHEMA + COMMAND_SCHEMA)
        self.a, self.b = self.connection("writer_a"), self.connection("writer_b")
        for db, pk, tenant in [(self.a, 1, 1), (self.b, 2, 2)]:
            db.execute(
                "INSERT INTO proof.parent(id,tenant_id,value) VALUES (%s,%s,10)", (pk, tenant)
            )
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

    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        db = connect(role)
        self.addCleanup(db.close)
        return db

    def state(self) -> list[Any]:
        result: list[Any] = []
        for table in ["parent", "journal", "command_receipt", "command_audit", "command_intent"]:
            rows = self.admin.execute(
                sql.SQL("SELECT * FROM proof.{} ORDER BY 1,2").format(sql.Identifier(table))
            ).fetchall()
            result.append(rows)
        return result

    def test_lost_application_response_returns_exact_receipt_without_second_effect(self) -> None:
        first = apply_command(self.a, self.command)
        self.a.close()  # Commit is confirmed; this models loss of the application response, not COMMIT transport loss.
        before = self.state()
        second = apply_command(self.connection("writer_a"), self.command)
        self.assertEqual(first, second)
        self.assertEqual(before, self.state())
        self.assertEqual(json.loads(first)["result"], {"object_id": 1, "revision": 1, "value": 12})
        self.assertEqual(
            self.admin.execute("SELECT value,revision FROM proof.parent WHERE id=1").fetchone(),
            (12, 1),
        )
        self.assertEqual([len(rows) for rows in before], [2, 3, 1, 1, 1])
        self.assertEqual(
            self.admin.execute("SELECT state FROM proof.command_intent").fetchall(), [("blocked",)]
        )
        other = {
            **self.command,
            "tenant": 2,
            "actor": "writer_b",
            "workspace": "workspace-b",
            "object_id": 2,
            "effect": False,
        }
        apply_command(self.b, other)
        self.assertEqual([len(rows) for rows in self.state()], [2, 4, 2, 2, 1])
        print("C14A RECEIPT_BYTES", len(first), flush=True)

    def test_invalid_schema_scope_and_changed_payload_never_mutate(self) -> None:
        apply_command(self.a, self.command)
        changes: list[dict[str, Any]] = [
            {"value": 13},
            {"effect": False},
            {"base_revision": 1},
            {"epoch": 2},
            {"actor": "writer_b"},
            {"workspace": "other"},
            {"generation": 2},
            {"tenant": 2},
            {"object_id": 2},
            {"schema": "unknown"},
            {"extra": True},
            {"value": None},
            {"value": True},
            {"value": "12"},
            {"base_revision": -1},
            {"effect": "true"},
            {"operation": "invalid"},
            {"tenant": None},
            {"actor": None},
            {"workspace": None},
        ]
        before = self.state()
        for change in changes:
            with self.subTest(change=change), self.assertRaises(psycopg.Error):
                apply_command(self.a, {**self.command, **change})
            self.assertEqual(before, self.state())
        missing = dict(self.command)
        del missing["effect"]
        with self.assertRaises(psycopg.Error):
            apply_command(self.a, missing)
        with self.assertRaises(psycopg.Error):
            apply_command(self.b, self.command)
        self.assertEqual(before, self.state())

    def test_new_commands_reject_bad_types_and_admission_with_existing_business_row(self) -> None:
        before = self.state()
        changes: list[tuple[dict[str, Any], str]] = [
            ({"schema": "unknown"}, "Invalid identity"),
            ({"tenant": 2}, "Invalid scope"),
            ({"actor": "writer_b"}, "Invalid scope"),
            ({"workspace": "other"}, "Current authority rejected"),
            ({"generation": 2}, "Current authority rejected"),
            ({"effect": "true"}, "Invalid type"),
            ({"value": "12"}, "Invalid type"),
            ({"value": None}, "Invalid type"),
            ({"value": True}, "Invalid type"),
            ({"value": 1.5}, "Invalid integer"),
            ({"base_revision": -1}, "Invalid integer"),
            ({"base_revision": 1}, "Expired or stale"),
            ({"tenant": None}, "Invalid type"),
            ({"actor": None}, "Invalid type"),
            ({"workspace": None}, "Invalid type"),
            ({"generation": None}, "Invalid type"),
            ({"epoch": None}, "Invalid type"),
            ({"operation": None}, "Invalid type"),
            ({"operation": "invalid"}, "Invalid identity"),
            ({"extra": True}, "Invalid shape"),
            ({"object_id": 2}, "query returned no rows"),
            ({"epoch": 2}, "Admission rejected"),
        ]
        for change, message in changes:
            with self.subTest(change=change), self.assertRaisesRegex(psycopg.Error, message):
                apply_command(self.a, {**self.command, **change})
            self.assertEqual(before, self.state())
        missing = dict(self.command)
        del missing["effect"]
        with self.assertRaisesRegex(psycopg.Error, "Invalid shape"):
            apply_command(self.a, missing)
        for value in (None, "null", "[]", "12"):
            with self.subTest(raw=value), self.assertRaisesRegex(psycopg.Error, "Invalid command"):
                self.a.execute("SELECT proof.apply_command(%s::jsonb)", (value,))
        for field, bad, restored, message in [
            ("workspace_open", False, True, "Admission rejected"),
            ("epoch", 2, 1, "Admission rejected"),
            ("admission_deadline", "2000-01-01", "2100-01-01", "Expired or stale"),
            ("allowed", False, True, "Current authority rejected"),
            ("session_expires", "2000-01-01", "2100-01-01", "Current authority rejected"),
        ]:
            query = sql.SQL("UPDATE proof.command_authority SET {}=%s WHERE tenant_id=1").format(
                sql.Identifier(field)
            )
            self.admin.execute(query, (bad,))
            with self.subTest(field=field), self.assertRaisesRegex(psycopg.Error, message):
                apply_command(self.a, self.command)
            self.assertEqual(before, self.state())
            self.admin.execute(query, (restored,))
        # The very same UUID still succeeds after every rejected first submission.
        first = apply_command(self.a, self.command)
        self.assertEqual(first, apply_command(self.a, dict(reversed(list(self.command.items())))))

    def test_current_rights_session_and_generation_precede_known_retry(self) -> None:
        first = apply_command(self.a, self.command)
        before = self.state()
        for field, bad, restored in [
            ("allowed", False, True),
            ("session_expires", "2000-01-01", "2100-01-01"),
            ("generation", 2, 1),
        ]:
            query = sql.SQL("UPDATE proof.command_authority SET {}=%s WHERE tenant_id=1").format(
                sql.Identifier(field)
            )
            self.admin.execute(query, (bad,))
            with self.subTest(field=field), self.assertRaises(psycopg.Error):
                apply_command(self.a, self.command)
            self.assertEqual(before, self.state())
            self.admin.execute(query, (restored,))
        self.a.execute("DELETE FROM proof.parent WHERE id=1")
        self.admin.execute(
            "UPDATE proof.command_authority SET admission_deadline='2000-01-01', epoch=2, workspace_open=false WHERE tenant_id=1"
        )
        before = self.state()
        self.assertEqual(apply_command(self.a, self.command), first)
        self.assertEqual(before, self.state())
        with self.assertRaises(psycopg.Error):
            apply_command(
                self.a, {**self.command, "operation": "00000000-0000-4000-8000-000000000002"}
            )
        self.assertEqual(before, self.state())

    def test_late_constraint_failure_rolls_back_mutation_journal_audit_and_intent(self) -> None:
        before = self.state()
        self.admin.execute(
            "ALTER TABLE proof.command_receipt ADD CONSTRAINT reject_receipt CHECK (octet_length(result)=0)"
        )
        with self.assertRaises(psycopg.errors.CheckViolation):
            apply_command(self.a, self.command)
        self.assertEqual(before, self.state())
        self.admin.execute("ALTER TABLE proof.command_receipt DROP CONSTRAINT reject_receipt")
        apply_command(self.a, self.command)
        self.assertEqual([len(rows) for rows in self.state()], [2, 3, 1, 1, 1])

    def test_writers_cannot_forge_authority_receipts_or_receive_before_outer_commit(self) -> None:
        for table in ["command_authority", "command_receipt", "command_audit", "command_intent"]:
            with self.subTest(table=table), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                self.a.execute(sql.SQL("DELETE FROM proof.{}").format(sql.Identifier(table)))
        with self.assertRaises(ValueError):
            apply_command(self.admin, self.command)
        self.a.execute("BEGIN")
        try:
            with self.assertRaises(ValueError):
                apply_command(self.a, self.command)
        finally:
            self.a.rollback()
        self.assertEqual([len(rows) for rows in self.state()], [2, 2, 0, 0, 0])

    def wait_blocked(self, worker: psycopg.Connection[tuple[Any, ...]], blocker: int) -> None:
        limit = time.monotonic() + 1.2
        while time.monotonic() < limit:
            row = self.admin.execute(
                "SELECT pg_blocking_pids(%s)", (worker.info.backend_pid,)
            ).fetchone()
            if row is not None and blocker in row[0]:
                return
            time.sleep(0.01)
        self.fail("Second SQL connection never demonstrably waited for the first")

    def test_concurrent_identical_retry_returns_one_receipt_and_one_effect(self) -> None:
        other = self.connection("writer_a")
        self.a.execute("BEGIN")
        first = self.a.execute("SELECT proof.apply_command(%s)", (Jsonb(self.command),)).fetchone()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(apply_command, other, self.command)
            try:
                self.wait_blocked(other, self.a.info.backend_pid)
                # Uncommitted domain/journal/receipt are invisible to this independent observer.
                self.assertEqual([len(rows) for rows in self.state()], [2, 2, 0, 0, 0])
                self.assertEqual(
                    self.admin.execute("SELECT value FROM proof.parent WHERE id=1").fetchone(),
                    (10,),
                )
            finally:
                self.a.commit()
            self.assertIsNotNone(first)
            self.assertEqual(pending.result(timeout=3), first[0] if first else None)
        self.assertEqual([len(rows) for rows in self.state()], [2, 3, 1, 1, 1])
        self.assertEqual(
            self.admin.execute("SELECT value,revision FROM proof.parent WHERE id=1").fetchone(),
            (12, 1),
        )

    def test_waiting_changed_retry_and_competing_revision_are_rejected_after_first_commit(
        self,
    ) -> None:
        races: list[tuple[int, dict[str, Any]]] = [
            (1, {"value": 13}),
            (2, {"operation": "00000000-0000-4000-8000-000000000003"}),
        ]
        for number, changed in races:
            command = {
                **self.command,
                "operation": f"00000000-0000-4000-8000-{number:012d}",
                "base_revision": number - 1,
            }
            other = self.connection("writer_a")
            self.a.execute("BEGIN")
            self.a.execute("SELECT proof.apply_command(%s)", (Jsonb(command),))
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(apply_command, other, {**command, **changed})
                try:
                    self.wait_blocked(other, self.a.info.backend_pid)
                finally:
                    self.a.commit()
                message = "Changed retry" if number == 1 else "Expired or stale"
                with self.assertRaisesRegex(psycopg.Error, message):
                    pending.result(timeout=3)
            self.assertEqual(
                [len(rows) for rows in self.state()], [2, 2 + number, number, number, number]
            )
            self.assertEqual(
                self.admin.execute("SELECT revision FROM proof.parent WHERE id=1").fetchone(),
                (number,),
            )

    def test_uncommitted_winner_disconnect_allows_waiter_to_accept_once(self) -> None:
        other = self.connection("writer_a")
        self.a.execute("BEGIN")
        self.a.execute("SELECT proof.apply_command(%s)", (Jsonb(self.command),))
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(apply_command, other, self.command)
            try:
                self.wait_blocked(other, self.a.info.backend_pid)
            finally:
                self.a.close()
            result = pending.result(timeout=3)
        self.assertEqual(json.loads(result)["result"], {"object_id": 1, "revision": 1, "value": 12})
        self.assertEqual([len(rows) for rows in self.state()], [2, 3, 1, 1, 1])
        self.assertEqual(
            self.admin.execute("SELECT value,revision FROM proof.parent WHERE id=1").fetchone(),
            (12, 1),
        )

    def test_session_and_admission_are_rechecked_after_real_business_lock_wait(self) -> None:
        before = self.state()
        for field in ("session_expires", "admission_deadline"):
            other = self.connection("writer_a")
            self.admin.execute(
                sql.SQL(
                    "UPDATE proof.command_authority SET {}=clock_timestamp()+interval '1 second' WHERE tenant_id=1"
                ).format(sql.Identifier(field))
            )
            self.a.execute("BEGIN")
            self.a.execute("SELECT id FROM proof.parent WHERE id=1 FOR UPDATE")
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(apply_command, other, self.command)
                try:
                    self.wait_blocked(other, self.a.info.backend_pid)
                    query = sql.SQL(
                        "SELECT clock_timestamp()<{} FROM proof.command_authority WHERE tenant_id=1"
                    ).format(sql.Identifier(field))
                    self.assertEqual(self.admin.execute(query).fetchone(), (True,))
                    limit = time.monotonic() + 1.2
                    while (
                        self.admin.execute(query).fetchone() == (True,) and time.monotonic() < limit
                    ):
                        time.sleep(0.01)
                    self.assertEqual(self.admin.execute(query).fetchone(), (False,))
                finally:
                    self.a.commit()
                with self.assertRaisesRegex(psycopg.Error, "Expired or stale"):
                    pending.result(timeout=3)
            self.assertEqual(before, self.state())
            self.admin.execute(
                sql.SQL(
                    "UPDATE proof.command_authority SET {}='2100-01-01' WHERE tenant_id=1"
                ).format(sql.Identifier(field))
            )

    def test_canonical_command_bytes_match_independent_python_for_valid_scalar_profile(
        self,
    ) -> None:
        profile = "command-json-ascii-v1"
        variants: list[dict[str, Any]] = [
            self.command,
            dict(reversed(list(self.command.items()))),
            {**self.command, "effect": False},
            {**self.command, "value": 0},
            {**self.command, "value": 999999999},
            {**self.command, "base_revision": 999999999},
            {**self.command, "workspace": "a" * 80},
            {**self.command, "epoch": 999999999},
            {
                **self.command,
                "actor": "writer_b",
                "tenant": 2,
                "object_id": 2,
                "workspace": "workspace-b",
            },
        ]
        for command in variants:
            expected = (
                profile
                + "\n"
                + json.dumps(command, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            ).encode("ascii")
            row = self.admin.execute("SELECT proof.command_bytes(%s)", (Jsonb(command),)).fetchone()
            self.assertEqual(row, (expected,))
        accepted = json.loads(apply_command(self.a, self.command))
        preimage = (
            profile
            + "\n"
            + json.dumps(self.command, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        ).encode("ascii")
        self.assertEqual(accepted["hash_profile"], profile)
        self.assertEqual(accepted["request_hash"], hashlib.sha256(preimage).hexdigest())
