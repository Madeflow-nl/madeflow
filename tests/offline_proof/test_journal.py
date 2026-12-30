"""Synthetic SQL proof: no MadeFlowTestCase outer transaction, settings or .env.

Two tenants and fixed timestamps mirror existing fixtures; independent commits require
standalone unittest. Discovery without the isolated runner is explicitly NOT evidence.
"""

from __future__ import annotations

import logging
import os
import platform
import unittest
from importlib.metadata import version
from typing import Any
from unittest.mock import patch

import psycopg

from tests.offline_proof.journal_fixture import SCHEMA, connect


class JournalProof(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        logging.info(
            "Runtime %s %s %s",
            platform.python_version(),
            platform.machine(),
            {name: version(name) for name in ("Django", "psycopg", "cryptography")},
        )

    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Run the isolated journal proof; this skip is not evidence")
        self.admin = self.connection("postgres")
        self.admin.execute(SCHEMA)
        self.a = self.connection("writer_a")
        self.b = self.connection("writer_b")

    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        connection = connect(role)
        self.addCleanup(connection.close)
        return connection

    def events(self, connection: psycopg.Connection[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        return connection.execute(
            "SELECT kind, object_id, operation, tenant_id, actor, payload "
            "FROM proof.journal ORDER BY event_id"
        ).fetchall()

    def rows(self, query: str) -> list[tuple[Any, ...]]:
        return self.admin.execute(query).fetchall()

    def insert(self, connection: psycopg.Connection[tuple[Any, ...]], pk: int, tenant: int) -> None:
        connection.execute(
            "INSERT INTO proof.parent VALUES (%s, %s, 10, 'SECRET-CANARY')", (pk, tenant)
        )

    def test_bulk_upsert_and_allowlisted_payload(self) -> None:
        self.a.execute("BEGIN")
        self.a.execute(
            "INSERT INTO proof.parent SELECT n, 1, 10, 'SECRET-CANARY' FROM generate_series(1,3) n"
        )
        self.a.execute("UPDATE proof.parent SET value=20")
        self.a.execute(
            "INSERT INTO proof.parent VALUES (1,1,30,'NEW-SECRET') ON CONFLICT(id) DO UPDATE SET value=30"
        )
        self.assertEqual(self.events(self.admin), [])
        self.a.commit()
        events = self.events(self.a)
        self.assertCountEqual(
            [(e[1], e[2], e[5]) for e in events],
            [
                (1, "INSERT", {"value": 10}),
                (2, "INSERT", {"value": 10}),
                (3, "INSERT", {"value": 10}),
                (1, "UPDATE", {"value": 20}),
                (2, "UPDATE", {"value": 20}),
                (3, "UPDATE", {"value": 20}),
                (1, "UPDATE", {"value": 30}),
            ],
        )
        self.assertEqual([e[5]["value"] for e in events if e[1] == 1], [10, 20, 30])
        self.assertTrue(all(e[3:5] == (1, "writer_a") for e in events))
        self.assertNotIn("SECRET", str(events))
        self.assertEqual(self.events(self.b), [])
        self.assertEqual(
            self.rows("SELECT id,value FROM proof.parent ORDER BY id"),
            [(1, 30), (2, 20), (3, 20)],
        )
        self.assertEqual(self.rows("SELECT count(DISTINCT txid) FROM proof.journal"), [(1,)])

    def test_cascade_keeps_ownership_and_relationship(self) -> None:
        self.insert(self.a, 1, 1)
        self.insert(self.b, 2, 2)
        self.a.execute("INSERT INTO proof.child VALUES (11,1,5,'SECRET'),(12,1,6,'SECRET')")
        self.a.execute("DELETE FROM proof.parent WHERE id=1")
        tombstones = [e for e in self.events(self.a) if e[2] == "DELETE"]
        self.assertCountEqual(
            [(e[0], e[1], e[3], e[5]) for e in tombstones],
            [
                ("parent", 1, 1, {"value": 10}),
                ("child", 11, 1, {"value": 5, "old_parent": 1, "parent": 1}),
                ("child", 12, 1, {"value": 6, "old_parent": 1, "parent": 1}),
            ],
        )
        self.assertEqual(self.rows("SELECT id FROM proof.parent"), [(2,)])
        self.assertEqual(self.rows("SELECT * FROM proof.child"), [])
        self.assertEqual(self.rows("SELECT * FROM proof.ownership"), [("parent", 2, 2)])
        self.assertEqual(len(self.events(self.b)), 1)

    def test_reverse_commit_and_rollback_have_no_sequence_cursor(self) -> None:
        for other_tenant, finish in ((False, "COMMIT"), (True, "COMMIT"), (True, "ROLLBACK")):
            with self.subTest(other_tenant=other_tenant, finish=finish):
                self.admin.execute(SCHEMA)
                second = self.b if other_tenant else self.connection("writer_a")
                self.a.execute("BEGIN")
                self.insert(self.a, 1, 1)
                first_id = self.a.execute("SELECT event_id FROM proof.journal").fetchall()[0][0]
                self.insert(second, 2, 2 if other_tenant else 1)
                visible = self.rows("SELECT event_id,object_id FROM proof.journal")
                self.assertEqual([v[1] for v in visible], [2])
                self.assertGreater(visible[0][0], first_id)
                self.assertEqual(self.rows("SELECT id FROM proof.parent"), [(2,)])
                self.a.execute(finish)
                expected = [(1,), (2,)] if finish == "COMMIT" else [(2,)]
                self.assertEqual(
                    self.rows("SELECT object_id FROM proof.journal ORDER BY object_id"),
                    expected,
                )
                self.assertEqual(
                    self.rows("SELECT id FROM proof.parent ORDER BY id"),
                    expected,
                )

    def test_nested_rollback_disconnect_and_application_failure_after_commit(self) -> None:
        self.a.execute("BEGIN")
        self.insert(self.a, 1, 1)
        self.a.execute("SAVEPOINT partial")
        self.insert(self.a, 2, 1)
        self.a.execute("ROLLBACK TO partial")
        self.a.commit()
        disconnected = self.connection("writer_a")
        disconnected.execute("BEGIN")
        self.insert(disconnected, 3, 1)
        disconnected.close()
        self.b.execute("BEGIN")
        self.insert(self.b, 4, 2)
        with self.assertRaisesRegex(RuntimeError, "response lost"):
            self.b.commit()
            self.b.close()
            raise RuntimeError("response lost in application after database commit")
        self.assertEqual(self.rows("SELECT id FROM proof.parent ORDER BY id"), [(1,), (4,)])
        self.assertEqual(
            self.rows("SELECT object_id FROM proof.journal ORDER BY object_id"),
            [(1,), (4,)],
        )

    def test_scope_invalid_input_and_maintenance_fail_closed(self) -> None:
        self.insert(self.a, 1, 1)
        self.insert(self.b, 2, 2)
        self.a.execute("INSERT INTO proof.child VALUES (11,1,5,'SECRET')")
        before = self.events(self.admin)
        for statement in (
            "UPDATE proof.parent SET tenant_id=2 WHERE id=1",
            "UPDATE proof.child SET parent_id=2 WHERE id=11",
            "INSERT INTO proof.parent VALUES (3,2,1,'SECRET')",
            "INSERT INTO proof.parent VALUES (3,1,-1,'SECRET')",
            "SET ROLE writer_b",
            "TRUNCATE proof.parent CASCADE",
            "ALTER TABLE proof.parent DISABLE TRIGGER USER",
            "DELETE FROM proof.journal",
        ):
            with self.subTest(statement=statement), self.assertRaises(psycopg.Error):
                self.a.execute(statement)
        self.assertEqual(
            self.a.execute("SELECT id FROM proof.parent ORDER BY id").fetchall(), [(1,)]
        )
        self.assertEqual(self.a.execute("SELECT parent_id FROM proof.child").fetchall(), [(1,)])
        self.assertEqual(self.events(self.admin), before)

    def test_capture_failure_rolls_back_source_and_missing_ownership_fails(self) -> None:
        self.admin.execute(
            "ALTER TABLE proof.journal ADD CONSTRAINT injected_failure CHECK (object_id <> 9)"
        )
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.insert(self.a, 9, 1)
        self.assertEqual(self.rows("SELECT * FROM proof.parent"), [])
        self.assertEqual(self.events(self.admin), [])
        self.assertEqual(self.rows("SELECT * FROM proof.ownership"), [])
        self.insert(self.a, 1, 1)
        self.admin.execute("DELETE FROM proof.ownership")
        before = self.events(self.admin)
        with self.assertRaises(psycopg.Error):
            self.a.execute("DELETE FROM proof.parent")
        self.assertEqual(self.events(self.admin), before)
        self.assertEqual(self.a.execute("SELECT id FROM proof.parent").fetchall(), [(1,)])

    def test_configuration_guard_rejects_missing_or_external_target(self) -> None:
        for override in (
            {"OFFLINE_PROOF_REQUIRED": ""},
            {"OFFLINE_PROOF_DB": "production"},
            {"DATABASE_URL": "postgres://external.invalid/live"},
        ):
            with self.subTest(override=override), patch.dict(os.environ, override):
                with self.assertRaises(RuntimeError):
                    connect("postgres")
