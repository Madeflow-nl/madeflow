"""Logical client restart/atomic activation proof; durable browser storage belongs to C09."""

from __future__ import annotations

import hashlib
import json
import os
import unittest
from copy import deepcopy
from typing import Any

import psycopg

from tests.offline_proof.journal_fixture import SCHEMA, connect
from tests.offline_proof.publication_fixture import PUBLICATION_SCHEMA, chunks, publish
from tests.offline_proof.replica_fixture import Replica


class ReplicaProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.admin = self.connection("postgres")
        self.admin.execute(SCHEMA + PUBLICATION_SCHEMA)
        self.a, self.b = self.connection("writer_a"), self.connection("writer_b")
        self.client = Replica([1, "writer_a"])
        self.client.state["pending"] = {
            "operation-1": {"base": 0, "object": "parent:1", "value": 99}
        }

    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        connection = connect(role)
        self.addCleanup(connection.close)
        return connection

    def insert(self, connection: psycopg.Connection[tuple[Any, ...]], pk: int, tenant: int) -> None:
        connection.execute(
            "INSERT INTO proof.parent VALUES (%s,%s,10,'SECRET-CANARY')", (pk, tenant)
        )

    def apply(self, group: list[dict[str, Any]]) -> None:
        for chunk in group:
            self.client.accept(json.loads(json.dumps(chunk)))

    def visible(self) -> dict[str, Any]:
        return {key: row for key, row in self.client.state["base"].items() if row is not None}

    def assert_source(self) -> None:
        expected = {
            f"parent:{pk}": {"value": value}
            for pk, value in self.a.execute("SELECT id,value FROM proof.parent").fetchall()
        }
        expected.update(
            {
                f"child:{pk}": {"value": value, "parent": parent}
                for pk, parent, value in self.a.execute(
                    "SELECT id,parent_id,value FROM proof.child"
                ).fetchall()
            }
        )
        self.assertEqual(self.visible(), expected)

    def test_snapshot_cut_and_writes_between_chunks_converge(self) -> None:
        self.insert(self.a, 1, 1)
        self.a.execute("INSERT INTO proof.child VALUES (11,1,5,'SECRET'),(12,1,6,'SECRET')")
        publish(self.admin, 1)
        self.a.execute("UPDATE proof.parent SET value=20")  # Committed, still unpublished.
        snapshot = chunks(self.a, snapshot=True)
        self.client.accept(snapshot[0])
        self.assertEqual((self.visible(), self.client.state["cursor"]), ({}, 0))
        with self.a.transaction():
            self.a.execute("UPDATE proof.parent SET value=30")
            self.a.execute("DELETE FROM proof.child WHERE id=11")
            self.a.execute("INSERT INTO proof.child VALUES (13,1,7,'SECRET')")
        publish(self.admin, 1)
        self.apply(snapshot[1:])
        self.assertEqual(self.visible()["parent:1"], {"value": 10})
        self.assertIn("child:11", self.visible())
        self.apply(chunks(self.a, after=self.client.state["cursor"]))
        self.assert_source()
        self.assertEqual(self.client.state["base"]["child:11"], None)

    def test_partial_group_restart_duplicate_and_activation_failure(self) -> None:
        with self.a.transaction():
            self.insert(self.a, 1, 1)
            self.a.execute("INSERT INTO proof.child VALUES (11,1,5,'SECRET'),(12,1,6,'SECRET')")
        publish(self.admin, 1)
        group = chunks(self.a)
        self.assertEqual(len(group), 3)
        pending = json.dumps(self.client.state["pending"], sort_keys=True)
        for chunk in group[:-1]:
            self.client.accept(chunk)
            before = json.dumps(self.client.state, sort_keys=True)
            for invalid in (
                {**chunk, "records": [["parent:999", {"value": 999}]]},
                {**chunk, "digest": "0" * 64},
            ):
                with self.assertRaises(ValueError):
                    self.client.accept(invalid)
                self.assertEqual(json.dumps(self.client.state, sort_keys=True), before)
            self.client.accept(chunk)
            self.client = Replica([1, "writer_a"], json.loads(json.dumps(self.client.state)))
            self.assertEqual((self.visible(), self.client.state["cursor"]), ({}, 0))
        with self.assertRaises(RuntimeError):
            self.client.accept(group[-1], fail=True)
        self.assertEqual((self.visible(), self.client.state["cursor"]), ({}, 0))
        self.client.accept(group[-1])
        self.assert_source()
        self.assertEqual(json.dumps(self.client.state["pending"], sort_keys=True), pending)

    def test_tombstones_reset_and_recreation_preserve_pending_and_revisions(self) -> None:
        self.insert(self.a, 1, 1)
        self.a.execute("INSERT INTO proof.child VALUES (11,1,5,'SECRET')")
        publish(self.admin, 1)
        old = chunks(self.a)
        self.apply(old)
        pending = json.dumps(self.client.state["pending"], sort_keys=True)
        self.a.execute("DELETE FROM proof.parent")
        publish(self.admin, 1)
        tombstone = chunks(self.a, after=1)
        self.apply(tombstone)
        self.apply(old)
        self.assertEqual(self.visible(), {})
        self.insert(self.a, 1, 1)
        publish(self.admin, 1)
        self.apply(chunks(self.a, after=2))
        self.apply(tombstone)
        self.assert_source()
        self.a.execute("UPDATE proof.parent SET value=44")
        publish(self.admin, 1)
        previous = deepcopy(
            (self.visible(), self.client.state["cursor"], self.client.state["pending"])
        )
        self.client.reset()
        self.assertEqual(
            (self.visible(), self.client.state["cursor"], self.client.state["pending"]), previous
        )
        with self.assertRaises(ValueError):
            self.apply(chunks(self.a, after=2))
        self.assertEqual(
            (self.visible(), self.client.state["cursor"], self.client.state["pending"]), previous
        )
        snapshot = chunks(self.a, snapshot=True)
        self.client.accept(snapshot[0])
        self.assertEqual((self.visible(), self.client.state["cursor"]), previous[:2])
        self.apply(snapshot[1:])
        self.assert_source()
        self.assertEqual(json.dumps(self.client.state["pending"], sort_keys=True), pending)

    def test_scope_corruption_and_missing_proof_leave_confirmed_work_unchanged(self) -> None:
        self.insert(self.a, 1, 1)
        self.insert(self.b, 2, 2)
        publish(self.admin, 1)
        publish(self.admin, 2)
        self.apply(chunks(self.a))
        self.a.execute("UPDATE proof.parent SET value=20")
        publish(self.admin, 1)
        good = chunks(self.a, after=1)[0]
        self.assertNotIn("SECRET", str(chunks(self.a)) + str(chunks(self.b)))
        self.assertEqual(chunks(self.b)[0]["scope"], [2, "writer_b"])
        variants = [
            chunks(self.b)[0],
            {**good, "scope": [1, "other_actor"]},
            {**good, "revision": -1},
            {**good, "revision": good["revision"] + 1},
            {**good, "total": 0},
            {**good, "end": False},
            {**good, "records": [["parent:1", {"value": 999}]]},
        ]
        missing = dict(good)
        del missing["digest"]
        for invalid in [*variants, missing]:
            before = json.dumps(self.client.state, sort_keys=True)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.client.accept(invalid)
            self.assertEqual(json.dumps(self.client.state, sort_keys=True), before)
        with self.assertRaises(ValueError):
            Replica([2, "writer_b"], self.client.state)
        with self.assertRaises(ValueError):
            chunks(self.a, after=-1)

    def test_empty_snapshot_completes_reset_without_losing_local_command(self) -> None:
        pending = json.dumps(self.client.state["pending"], sort_keys=True)
        self.client.reset()
        self.apply(chunks(self.a, snapshot=True))
        self.assertEqual(
            (self.visible(), self.client.state["cursor"], self.client.state["reset_required"]),
            ({}, 0, False),
        )
        self.assertEqual(json.dumps(self.client.state["pending"], sort_keys=True), pending)

    def test_complete_but_orphaned_relationship_is_rejected(self) -> None:
        self.insert(self.a, 1, 1)
        publish(self.admin, 1)
        chunk = chunks(self.a)[0]
        records = [["child:11", {"value": 5, "parent": 999}]]
        chunk.update(
            records=records,
            digest=hashlib.sha256(
                json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
            ).hexdigest(),
        )
        before = json.dumps(self.client.state, sort_keys=True)
        with self.assertRaisesRegex(ValueError, "relationships"):
            self.client.accept(chunk)
        self.assertEqual(json.dumps(self.client.state, sort_keys=True), before)

    def test_duplicate_snapshot_tail_does_not_block_later_feed(self) -> None:
        self.insert(self.a, 1, 1)
        self.a.execute("INSERT INTO proof.child VALUES (11,1,5,'SECRET'),(12,1,6,'SECRET')")
        publish(self.admin, 1)
        snapshot = chunks(self.a, snapshot=True)
        self.apply(snapshot)
        pending = deepcopy(self.client.state["pending"])
        self.client.accept(snapshot[-1])
        self.assertIsNone(self.client.state["stage"])
        self.a.execute("UPDATE proof.parent SET value=20")
        publish(self.admin, 1)
        self.apply(chunks(self.a, after=1))
        self.assert_source()
        self.assertEqual(self.client.state["pending"], pending)
