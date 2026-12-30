"""C16d2: coordinator SIGKILL while a real pg_restore is mid-transaction; fenced exact resume."""

from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

import psycopg

from tests.offline_proof import test_restore_database as database
from tests.offline_proof.restore_control import Control, apply_guarded
from tests.offline_proof.restore_database_fixture import ENVIRONMENT, RestoreWire
from tests.offline_proof.signed_receipt_fixture import AckIssuer

# The child only opens the restoring attempt, reports it and then waits: the real coordinator.
COORDINATOR = """
import json, sys
from pathlib import Path
from tests.offline_proof.restore_control import Control
control = Control.attach(Path(sys.argv[1]), sys.argv[2])
with control.restore(sys.argv[3]) as attempt:
    print(json.dumps(attempt.record), flush=True)
    sys.stdin.read()
"""
CATALOG = (
    "SELECT 'c', conrelid::regclass::text, conname, pg_get_constraintdef(oid) FROM pg_constraint"
    " WHERE connamespace='proof'::regnamespace UNION ALL SELECT 'p', tablename, policyname, qual"
    " FROM pg_policies WHERE schemaname='proof' UNION ALL SELECT 'g', relname, '', relacl::text"
    " FROM pg_class WHERE relnamespace='proof'::regnamespace ORDER BY 1,2,3"
)
STALE = (
    "SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'c16d2-restore-%' "
    "AND wait_event_type='Lock' AND backend_xid IS NOT NULL"
)


class RestoreCrashProof(unittest.TestCase):
    owner: psycopg.Connection[tuple[Any, ...]]
    actor: psycopg.Connection[tuple[Any, ...]]
    control: Control
    path: Path

    # Same isolated setup, connections and exact table/sequence state as C16b, plus the catalog.
    def setUp(self) -> None:
        cast(Any, database.DatabaseRestoreProof).setUp(self)

    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        db: psycopg.Connection[tuple[Any, ...]]
        db = cast(Any, database.DatabaseRestoreProof).connection(self, role)
        return db

    def state(self) -> dict[str, Any]:
        result: dict[str, Any] = cast(Any, database.DatabaseRestoreProof).state(self)
        return {**result, "catalog": self.owner.execute(CATALOG).fetchall()}

    def stale(self) -> int:
        row = self.owner.execute(STALE).fetchone()
        assert row is not None
        return int(row[0])

    def gate_held(self) -> bool:
        fd = os.open(self.path / "gate.lock", os.O_RDONLY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
        return False

    def blocked(self, commands: list[dict[str, Any]], generations: list[str]) -> int:
        count, issuer = 0, AckIssuer()
        with patch("tests.offline_proof.restore_control.apply_signed") as entry:
            for generation in generations:
                for command in commands:
                    with self.assertRaisesRegex(ValueError, "Restore reconciliation required"):
                        apply_guarded(
                            self.control, generation, self.owner, self.actor, command, issuer
                        )
                    count += 1
            entry.assert_not_called()
        self.assertEqual(issuer.calls, 0)
        return count

    def test_coordinator_crash_during_sql_body_fences_and_resumes_exactly(self) -> None:
        before, wire, issuer = self.control.snapshot(), RestoreWire(), AckIssuer()
        commands = [
            {
                "schema": "command-proof-v1",
                "tenant": 1,
                "actor": "writer_a",
                "workspace": "workspace-a",
                "generation": 1,
                "epoch": 1,
                "operation": f"00000000-0000-4000-8000-{i + 1:012d}",
                "object_id": 1,
                "base_revision": i,
                "value": value,
                "effect": False,
            }
            for i, value in enumerate((12, 15, 18))
        ]
        args = (self.control, before["generation_uuid"], self.owner, self.actor)
        apply_guarded(*args, commands[0], issuer)
        baseline = self.state()
        with self.control.accept(before["generation_uuid"], before["counter"]):
            backup = wire.exchange("backup", {k: before[k] for k in ("generation_uuid", "counter")})
        digest = backup["manifest_sha256"]
        for command in commands[1:]:
            apply_guarded(*args, command, issuer)
        post = self.state()
        self.assertNotEqual(post, baseline)
        child = subprocess.Popen(  # noqa: S603 - own interpreter, fixed coordinator source
            [sys.executable, "-c", COORDINATOR, str(self.path), ENVIRONMENT, digest],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        assert child.stdout is not None and child.stdin is not None
        attempt = json.loads(child.stdout.readline())
        self.assertEqual((attempt["state"], attempt["counter"]), ("restoring", 2))
        self.assertTrue(self.gate_held())
        wire.exchange("restore-start", {"manifest_sha256": digest})
        self.assertEqual(self.stale(), 1)
        os.kill(child.pid, signal.SIGKILL)
        self.assertEqual(child.wait(timeout=10), -signal.SIGKILL)
        child.stdin.close()
        child.stdout.close()
        # The coordinator is gone, its pg_restore is not: still waiting inside its transaction.
        self.assertEqual(self.stale(), 1)
        self.assertFalse(self.gate_held())
        self.assertEqual(self.control.snapshot(), attempt)
        generations = [before["generation_uuid"], attempt["generation_uuid"]]
        retries_during_crash = self.blocked(commands, generations)
        for wrong, message in (
            ({}, "Explicit resume required"),
            ({"resume_id": before["generation_uuid"]}, "Resume attempt differs"),
        ):
            with self.assertRaisesRegex(ValueError, message):
                with self.control.restore(digest, **wrong):
                    raise AssertionError("Wrong resume entered its body")
        self.assertEqual(self.control.snapshot(), attempt)
        with self.control.restore(digest, resume_id=attempt["restore_id"]) as resumed:
            self.assertEqual(resumed.record, attempt)
            wire.exchange("fence", {})
            self.assertEqual(self.stale(), 0)
            self.assertEqual(self.state(), post)  # Killed transaction rolled back completely.
            wire.exchange("restore", {"manifest_sha256": digest})
            self.assertEqual(self.state(), baseline)
            self.owner.execute(
                "UPDATE proof.command_authority SET generation=%s", (attempt["counter"],)
            )
            resumed.ready(digest)
        current = self.control.snapshot()
        self.assertEqual(current, {**attempt, "state": "ready"})
        retries_after = self.blocked(commands, generations[:1])
        restored, calls = self.state(), issuer.calls
        retries_after += self.blocked(commands, generations[1:])
        self.assertEqual((self.state(), issuer.calls), (restored, calls))
        fresh = {
            **commands[0],
            "operation": "00000000-0000-4000-8000-000000000004",
            "generation": 2,
            "base_revision": 1,
            "value": 20,
        }
        fresh_args = (self.control, current["generation_uuid"], self.owner, self.actor, fresh)
        ack_d = apply_guarded(*fresh_args, issuer)
        after_d = self.state()
        self.assertEqual(apply_guarded(*fresh_args, None), ack_d)  # Exact retry, no new signing.
        self.assertEqual(self.state(), after_d)
        self.assertEqual(
            self.owner.execute("SELECT value,revision FROM proof.parent").fetchone(), (20, 2)
        )
        print(
            "C16D2 RESTORE_CRASH_EVIDENCE "
            + json.dumps(
                {
                    "manifest_sha256": digest,
                    "control": current,
                    "coordinator_exit": -signal.SIGKILL,
                    "retries_blocked_during_crash": retries_during_crash,
                    "retries_blocked_after_ready": retries_after,
                    "wrong_resumes_refused": 2,
                },
                sort_keys=True,
            ),
            flush=True,
        )
