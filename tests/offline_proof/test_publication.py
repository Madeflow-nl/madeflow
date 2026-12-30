"""Independent PostgreSQL transactions; no Django settings or surrounding test transaction."""

from __future__ import annotations

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import psycopg

from tests.offline_proof.journal_fixture import SCHEMA, connect
from tests.offline_proof.publication_fixture import PUBLICATION_SCHEMA, chunks, publish


class PublicationProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.admin = self.connection("postgres")
        self.admin.execute(SCHEMA + PUBLICATION_SCHEMA)
        self.a, self.b = self.connection("writer_a"), self.connection("writer_b")

    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        connection = connect(role)
        self.addCleanup(connection.close)
        return connection

    def insert(self, db: psycopg.Connection[tuple[Any, ...]], pk: int, tenant: int) -> None:
        db.execute("INSERT INTO proof.parent VALUES (%s,%s,10,'SECRET-CANARY')", (pk, tenant))

    def test_late_lower_event_after_saved_cursor_and_rollback(self) -> None:
        other = self.connection("writer_a")
        self.a.execute("BEGIN")
        self.insert(self.a, 1, 1)
        first = self.a.execute("SELECT event_id FROM proof.journal").fetchall()[0][0]
        self.insert(other, 2, 1)
        self.assertGreater(
            other.execute("SELECT event_id FROM proof.journal").fetchall()[0][0], first
        )
        publish(self.admin, 1)
        group = chunks(other)
        self.assertEqual(group[0]["records"], [["parent:2", {"value": 10}]])
        saved = group[0]["revision"]
        self.a.commit()
        publish(self.admin, 1)
        later = chunks(self.a, after=saved)
        self.assertGreater(later[0]["revision"], saved)
        self.assertEqual([c["records"][0][0] for c in later], ["parent:1", "parent:2"])
        self.a.execute("BEGIN")
        self.insert(self.a, 3, 1)
        publish(self.admin, 1)
        self.a.rollback()
        self.assertEqual(chunks(self.a, after=later[0]["revision"]), [])

    def test_disconnect_rolls_back_publication_receipt_and_cursor(self) -> None:
        self.insert(self.a, 1, 1)
        for point in ("group", "receipt"):
            broken = self.connection("postgres")

            def crash(
                stage: str, target: str = point, db: psycopg.Connection[tuple[Any, ...]] = broken
            ) -> None:
                if stage == target:
                    db.close()
                    raise RuntimeError("publisher disconnected")

            with self.subTest(point=point), self.assertRaises(RuntimeError):
                publish(broken, 1, hook=crash)
            self.assertEqual(chunks(self.a), [])
            self.assertEqual(self.admin.execute("SELECT * FROM proof.published_tx").fetchall(), [])
        publish(self.connection("postgres"), 1)
        group = chunks(self.a)
        publish(self.connection("postgres"), 1)
        self.assertEqual(chunks(self.a), group)
        self.assertEqual(group[0]["revision"], 1)
        self.assertEqual(group[0]["records"], [["parent:1", {"value": 10}]])

    def test_concurrent_publishers_retry_entire_cut_without_duplicates(self) -> None:
        self.insert(self.a, 1, 1)
        barrier, cuts = Barrier(2), []

        def worker() -> int:
            first = True

            def pause(stage: str) -> None:
                nonlocal first
                if stage == "cut":
                    cuts.append(stage)
                    if first:
                        first = False
                        barrier.wait(timeout=5)

            with connect("postgres") as db:
                return publish(db, 1, hook=pause)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker), pool.submit(worker)]
            self.assertEqual([f.result(timeout=10) for f in futures], [1, 1])
        self.assertGreaterEqual(len(cuts), 3)
        self.assertEqual(
            self.admin.execute("SELECT count(*) FROM proof.published_tx").fetchall(), [(1,)]
        )
        self.assertEqual(chunks(self.a)[0]["revision"], 1)

    def test_source_write_during_cut_is_deferred_without_loss(self) -> None:
        self.insert(self.a, 1, 1)

        def write(stage: str) -> None:
            if stage == "cut":
                self.a.execute("UPDATE proof.parent SET value=20")

        publish(self.admin, 1, hook=write)
        self.assertEqual(chunks(self.a)[0]["records"], [["parent:1", {"value": 10}]])
        publish(self.admin, 1)
        self.assertEqual(chunks(self.a, after=1)[0]["records"], [["parent:1", {"value": 20}]])
        self.assertEqual(self.a.execute("SELECT value FROM proof.parent").fetchall(), [(20,)])

    def test_reader_scope_and_invalid_cursor_fail_closed(self) -> None:
        self.insert(self.a, 1, 1)
        self.insert(self.b, 2, 2)
        publish(self.admin, 1)
        publish(self.admin, 2)
        self.assertEqual(chunks(self.a)[0]["scope"], [1, "writer_a"])
        self.assertEqual(chunks(self.b)[0]["records"], [["parent:2", {"value": 10}]])
        self.assertNotIn("SECRET", str(chunks(self.a)) + str(chunks(self.b)))
        with self.assertRaises(ValueError):
            chunks(self.a, after=-1)
        with self.assertRaises(ValueError):
            chunks(self.admin)
        with self.assertRaises(ValueError):
            publish(self.a, 2)

    def test_empty_snapshot_has_complete_manifest(self) -> None:
        group = chunks(self.a, snapshot=True)
        self.assertEqual(len(group), 1)
        self.assertEqual(
            (group[0]["revision"], group[0]["total"], group[0]["end"], group[0]["records"]),
            (0, 1, True, []),
        )
