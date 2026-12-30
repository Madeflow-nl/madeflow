"""Independent native generation gate spans real PostgreSQL commit and rollback."""

from __future__ import annotations

import fcntl
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import patch

import psycopg
from psycopg import sql

from tests.offline_proof.command_fixture import COMMAND_SCHEMA
from tests.offline_proof.journal_fixture import SCHEMA, connect
from tests.offline_proof.restore_control import Control, apply_guarded
from tests.offline_proof.signed_receipt_fixture import SIGNED_SCHEMA, AckIssuer

MANIFEST = "c" * 64


class RestoreAcceptanceProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        if os.environ.get("OFFLINE_PROOF_CONTROL") != "/proof-control":
            raise RuntimeError("Independent control volume required")
        directory = tempfile.TemporaryDirectory(dir="/proof-control")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.control = Control.initialize(self.path, "synthetic-environment")
        self.generation = self.control.snapshot()["generation_uuid"]
        self.owner, self.observer = self.connection("postgres"), self.connection("postgres")
        self.owner.execute(SCHEMA + COMMAND_SCHEMA + SIGNED_SCHEMA)
        self.actor = self.connection("writer_a")
        self.actor.execute("INSERT INTO proof.parent(id,tenant_id,value) VALUES (1,1,10)")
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

    def _commit_boundary(self, rollback: bool) -> None:
        # Lifecycle: retain native gate across actual SQL commit/rollback, then permit restore.
        stored, release, requested = Event(), Event(), Event()
        original = self.state()

        def hook(phase: str) -> None:
            if phase == "stored":
                stored.set()
                if not release.wait(5):
                    raise RuntimeError("Missing test release")
                if rollback:
                    raise RuntimeError("deliberate rollback")

        def restore() -> list[Any]:
            requested.set()
            with self.control.restore(MANIFEST) as attempt:
                state = self.state()
                attempt.ready(MANIFEST)
                return state

        with ThreadPoolExecutor(max_workers=2) as pool:
            accepted = pool.submit(
                apply_guarded,
                self.control,
                self.generation,
                self.owner,
                self.actor,
                self.command,
                self.issuer,
                hook,
            )
            try:
                self.assertTrue(stored.wait(5))
                self.assertEqual(self.state(), original)
                with (
                    (self.path / "gate.lock").open("rb") as lock,
                    self.assertRaises(BlockingIOError),
                ):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                restored = pool.submit(restore)
                self.assertTrue(requested.wait(5))
                self.assertFalse(restored.done())
            finally:
                release.set()
            if rollback:
                with self.assertRaisesRegex(RuntimeError, "deliberate rollback"):
                    accepted.result(timeout=5)
            else:
                ack = accepted.result(timeout=5)
                self.assertEqual(
                    self.observer.execute("SELECT envelope FROM proof.signed_ack").fetchone(),
                    (ack,),
                )
            after = restored.result(timeout=5)
        self.assertEqual(self.state(), after)
        if rollback:
            self.assertEqual(after, original)
        else:
            self.assertNotEqual(after, original)
        self.assertEqual(
            self.observer.execute("SELECT value,revision FROM proof.parent WHERE id=1").fetchone(),
            (10, 0) if rollback else (12, 1),
        )
        self.assertEqual(
            self.observer.execute("SELECT count(*) FROM proof.command_intent").fetchone(),
            (0,) if rollback else (1,),
        )
        self.assertEqual(self.issuer.calls, 1)
        self.assertEqual(self.control.snapshot()["counter"], 2)
        print("C16A2 SQL_BOUNDARY", "rollback" if rollback else "commit", flush=True)

    def test_exclusive_restore_waits_for_real_mutation_receipt_and_intent_commit(self) -> None:
        self._commit_boundary(False)

    def test_exclusive_restore_starts_only_after_real_sql_rollback(self) -> None:
        self._commit_boundary(True)

    def test_old_known_and_unknown_retry_are_rejected_before_sql_entry(self) -> None:
        args = (self.control, self.generation, self.owner, self.actor)
        ack = apply_guarded(*args, self.command, self.issuer)
        self.assertEqual(apply_guarded(*args, self.command, None), ack)
        before, calls = self.state(), self.issuer.calls
        with self.control.restore(MANIFEST) as attempt:
            attempt.ready(
                MANIFEST
            )  # Only control rotates; SQL authority intentionally remains old.
        with patch("tests.offline_proof.restore_control.apply_signed") as entry:
            for operation in (self.command["operation"], "00000000-0000-4000-8000-000000000002"):
                with self.subTest(operation=operation), self.assertRaises(ValueError):
                    apply_guarded(*args, {**self.command, "operation": operation}, self.issuer)
            entry.assert_not_called()
        self.assertEqual((self.state(), self.issuer.calls), (before, calls))
        self.assertEqual(
            self.observer.execute("SELECT envelope FROM proof.signed_ack").fetchone(), (ack,)
        )

    def test_original_command_is_copied_before_waiting_on_external_gate(self) -> None:
        waiting, accept = Event(), self.control.accept

        def observed(generation: str, counter: int) -> Any:
            waiting.set()
            return accept(generation, counter)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.control._gate(exclusive=True):
                with patch.object(self.control, "accept", side_effect=observed):
                    result = pool.submit(
                        apply_guarded,
                        self.control,
                        self.generation,
                        self.owner,
                        self.actor,
                        self.command,
                        self.issuer,
                    )
                    self.assertTrue(waiting.wait(5))
                    self.command.update(value=99, generation=2, actor="writer_b")
            result.result(timeout=5)
        self.assertEqual(
            self.observer.execute("SELECT value,revision FROM proof.parent WHERE id=1").fetchone(),
            (12, 1),
        )
        self.assertEqual((self.command["value"], self.issuer.calls), (99, 1))
