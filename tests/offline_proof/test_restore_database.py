"""Actual PG16 archive restore with original acknowledged and unacknowledged commands."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import psycopg
from psycopg import sql

from tests.offline_proof.command_fixture import COMMAND_SCHEMA
from tests.offline_proof.journal_fixture import SCHEMA, connect
from tests.offline_proof.restore_control import Control, apply_guarded
from tests.offline_proof.restore_database_fixture import ENVIRONMENT, Archive, RestoreWire, encode
from tests.offline_proof.restore_provider import PROVIDER_SCHEMA, Provider
from tests.offline_proof.signed_receipt_fixture import (
    SIGNED_SCHEMA,
    AckIssuer,
)
from tests.offline_proof.signed_receipt_fixture import (
    encode as command_json,
)


class DatabaseRestoreProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        if os.environ.get("OFFLINE_PROOF_CONTROL") != "/proof-control":
            raise RuntimeError("Independent control volume required")
        directory = tempfile.TemporaryDirectory(dir="/proof-control")
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "control"
        self.path.mkdir(mode=0o700)
        self.provider_path = Path(directory.name) / "provider"
        self.provider_path.mkdir(mode=0o700)
        self.control = Control.initialize(self.path, ENVIRONMENT)
        self.owner = self.connection("postgres")
        self.owner.execute(SCHEMA + COMMAND_SCHEMA + SIGNED_SCHEMA + PROVIDER_SCHEMA)
        self.actor = self.connection("writer_a")
        self.actor.execute("INSERT INTO proof.parent(id,tenant_id,value) VALUES (1,1,10)")

    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        db = connect(role)
        db.prepare_threshold = None  # Restore replaces schema OIDs; no stale prepared statements.
        self.addCleanup(db.close)
        return db

    def state(self) -> dict[str, Any]:
        tables = [
            "parent",
            "child",
            "ownership",
            "journal",
            "command_authority",
            "command_receipt",
            "command_audit",
            "command_intent",
            "signed_ack",
            "provider_effect_receipt",
        ]
        result: dict[str, Any] = {
            name: self.owner.execute(
                sql.SQL("SELECT * FROM proof.{} ORDER BY 1,2").format(sql.Identifier(name))
            ).fetchall()
            for name in tables
        }
        result["sequence"] = self.owner.execute(
            "SELECT last_value,is_called FROM proof.journal_event_id_seq"
        ).fetchone()
        return result

    def arrange_effects(self, commands: list[dict[str, Any]]) -> tuple[list[bytes], list[Any]]:
        provider = Provider.initialize(self.provider_path)
        hashes = []
        for command in commands:
            row = self.owner.execute(
                "SELECT request_hash FROM proof.command_receipt WHERE tenant_id=%s AND operation=%s",
                (command["tenant"], command["operation"]),
            ).fetchone()
            assert row is not None
            request_hash = bytes(row[0])
            hashes.append(request_hash)
            receipt = provider.execute_for_test(command, request_hash)
            self.owner.execute(
                "INSERT INTO proof.provider_effect_receipt VALUES (%s,%s,%s)",
                (command["tenant"], command["operation"], receipt),
            )
        self.assertEqual(len(self.state()["provider_effect_receipt"]), 2)
        provider.remove_receipt_for_test(commands[1]["tenant"], commands[1]["operation"])
        events = provider.executions()
        self.assertEqual(len(events), 2)
        return hashes, events

    def reconcile_effects(
        self, commands: list[dict[str, Any]], hashes: list[bytes], events: list[Any]
    ) -> None:
        provider, before = Provider(self.provider_path), self.state()
        with patch.object(
            Provider, "execute_for_test", side_effect=AssertionError("Forbidden dispatch")
        ) as dispatch:
            known, unknown = (
                provider.reconcile(command, digest)
                for command, digest in zip(commands, hashes, strict=True)
            )
            self.assertEqual((known["status"], unknown["status"]), ("provider-executed", "unknown"))
            self.assertFalse(known["may_execute"] or unknown["may_execute"])
            self.assertEqual(known["receipt"], events[0][2])
            for change in ({"tenant": 2}, {"generation": 2}, {"actor": "writer_b"}):
                command = {**commands[0], **change}
                digest = hashlib.sha256(b"command-json-ascii-v1\n" + command_json(command)).digest()
                self.assertEqual(provider.reconcile(command, digest)["status"], "unknown")
            self.assertEqual(provider.reconcile(commands[0], bytes(32))["status"], "unknown")
            dispatch.assert_not_called()
        self.assertEqual((provider.executions(), self.state()), (events, before))

    def test_bad_protocol_cannot_start_a_database_tool(self) -> None:
        nonce = "a" * 32
        good = {"id": 1, "nonce": nonce, "action": "backup", "body": {}}
        with patch("tests.offline_proof.restore_database_fixture.subprocess.check_output") as tool:
            for change in (
                {"id": True},
                {"nonce": "b" * 32},
                {"action": "restore"},
                {"extra": 1},
                {},
            ):
                archive = Archive([], self.path, self.owner.info.dbname, nonce)
                with self.subTest(change=change), self.assertRaises(ValueError):
                    archive.reply(encode({**good, **change}))
            tool.assert_not_called()

    def test_corrupt_or_missing_provider_receipt_never_grants_execution(self) -> None:
        command: dict[str, Any] = {
            "schema": "command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": "00000000-0000-4000-8000-000000000009",
            "object_id": 1,
            "base_revision": 0,
            "value": 12,
            "effect": True,
        }
        apply_guarded(
            self.control,
            self.control.snapshot()["generation_uuid"],
            self.owner,
            self.actor,
            command,
            AckIssuer(),
        )
        row = self.owner.execute("SELECT request_hash FROM proof.command_receipt").fetchone()
        assert row is not None
        digest = bytes(row[0])
        provider = Provider.initialize(self.provider_path)
        receipt = provider.execute_for_test(command, digest)
        self.assertEqual(provider.execute_for_test(command, digest), receipt)
        events = provider.executions()
        self.assertEqual(len(events), 1)
        altered = {**command, "value": 13}
        changed_hash = hashlib.sha256(b"command-json-ascii-v1\n" + command_json(altered)).digest()
        with self.assertRaises(ValueError):
            provider.execute_for_test(altered, changed_hash)
        malformed = [
            b"{",
            b"[]",
            receipt[:-1] + b',"tenant":1}',
            command_json({**json.loads(receipt), "execution_id": "invalid"}),
            command_json({**json.loads(receipt), "tenant": True}),
            command_json({**json.loads(receipt), "generation": 2}),
        ]
        with patch.object(
            Provider, "execute_for_test", side_effect=AssertionError("Forbidden dispatch")
        ) as dispatch:
            for raw in malformed:
                with sqlite3.connect(provider.path) as db:
                    db.execute("UPDATE receipts SET receipt=?", (raw,))
                self.assertEqual(
                    Provider(self.provider_path).reconcile(command, digest),
                    {"status": "unknown", "may_execute": False, "receipt": None},
                )
            provider.remove_receipt_for_test(1, command["operation"])
            self.assertEqual(provider.reconcile(command, digest)["status"], "unknown")
            dispatch.assert_not_called()
        self.assertEqual(provider.executions(), events)

    def test_real_restore_preserves_control_and_blocks_all_original_retries(self) -> None:
        # Lifecycle: actual backup, post-backup commits, exclusive restore, verified promotion.
        before = self.control.snapshot()
        wire, issuer = RestoreWire(), AckIssuer()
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
                "effect": True,
            }
            for i, value in enumerate((12, 15, 18))
        ]
        args = (self.control, before["generation_uuid"], self.owner, self.actor)
        ack_a = apply_guarded(*args, commands[0], issuer)
        baseline = self.state()
        with self.control.accept(before["generation_uuid"], before["counter"]):
            backup = wire.exchange("backup", {k: before[k] for k in ("generation_uuid", "counter")})
        manifest = backup["manifest"]
        self.assertEqual(
            set(manifest),
            {
                "schema",
                "database",
                "environment_id",
                "generation_uuid",
                "counter",
                "postgres_version",
                "dump_bytes",
                "dump_sha256",
            },
        )
        self.assertEqual(
            {k: manifest[k] for k in ("environment_id", "generation_uuid", "counter")},
            {k: before[k] for k in ("environment_id", "generation_uuid", "counter")},
        )
        self.assertEqual(
            (manifest["schema"], manifest["database"], manifest["postgres_version"]),
            ("c16b-backup-proof-v1", self.owner.info.dbname, self.owner.info.server_version),
        )
        ack_b = apply_guarded(*args, commands[1], issuer)
        apply_guarded(*args, commands[2], issuer)  # Deliberately discard C response; not HTTP loss.
        self.assertEqual(
            self.owner.execute("SELECT value,revision FROM proof.parent").fetchone(), (18, 3)
        )
        self.assertEqual(len(self.state()["signed_ack"]), 3)
        original_commands = [command_json(command) for command in commands]
        with self.control.accept(before["generation_uuid"], before["counter"]):
            hashes, events = self.arrange_effects(commands[1:])
        digest = backup["manifest_sha256"]
        with self.control.restore(digest) as attempt:
            self.assertEqual((attempt.record["counter"], attempt.record["state"]), (2, "restoring"))
            reply = wire.exchange("restore", {"manifest_sha256": digest})
            self.assertEqual(reply["manifest"], manifest)
            self.assertEqual(self.state(), baseline)  # All tables plus actual sequence state.
            self.assertEqual(
                self.owner.execute("SELECT envelope FROM proof.signed_ack").fetchone(), (ack_a,)
            )
            self.owner.execute(
                "UPDATE proof.command_authority SET generation=%s", (attempt.record["counter"],)
            )
            attempt.ready(digest)
        current = self.control.snapshot()
        self.assertEqual(current, {**attempt.record, "state": "ready"})
        self.assertNotEqual(current["generation_uuid"], before["generation_uuid"])
        restored, calls = self.state(), issuer.calls
        with patch("tests.offline_proof.restore_control.apply_signed") as entry:
            for generation in (before["generation_uuid"], current["generation_uuid"]):
                for command in commands:
                    with (
                        self.subTest(generation=generation, operation=command["operation"]),
                        self.assertRaises(ValueError),
                    ):
                        apply_guarded(
                            self.control, generation, self.owner, self.actor, command, issuer
                        )
            entry.assert_not_called()
        self.assertEqual((self.state(), issuer.calls), (restored, calls))
        self.assertEqual(json.loads(json.loads(ack_b)["payload"])["result"]["value"], 15)
        self.assertEqual(
            self.owner.execute("SELECT value,revision FROM proof.parent").fetchone(), (12, 1)
        )
        self.assertEqual(restored["command_receipt"], baseline["command_receipt"])
        self.assertEqual(restored["signed_ack"], baseline["signed_ack"])
        self.reconcile_effects(commands[1:], hashes, events)
        fresh = {
            **commands[0],
            "operation": "00000000-0000-4000-8000-000000000004",
            "generation": 2,
            "base_revision": 1,
            "value": 20,
            "effect": False,
        }
        fresh_args = (self.control, current["generation_uuid"], self.owner, self.actor, fresh)
        ack_d = apply_guarded(*fresh_args, issuer)
        after_d, signed = self.state(), issuer.calls
        self.assertEqual(apply_guarded(*fresh_args, None), ack_d)
        self.assertEqual((self.state(), issuer.calls), (after_d, signed))
        self.assertEqual(
            self.owner.execute("SELECT value,revision FROM proof.parent").fetchone(), (20, 2)
        )
        self.assertEqual(
            (
                len(after_d["command_receipt"]),
                len(after_d["signed_ack"]),
                len(after_d["command_intent"]),
            ),
            (2, 2, 1),
        )
        self.assertEqual(after_d["command_intent"], baseline["command_intent"])
        self.assertEqual(after_d["provider_effect_receipt"], [])
        self.assertEqual([command_json(command) for command in commands], original_commands)
        self.reconcile_effects(commands[1:], hashes, events)
        print(
            "C16B RESTORE_EVIDENCE "
            + json.dumps(
                {
                    "manifest": manifest,
                    "manifest_sha256": digest,
                    "control": current,
                    "accepted_before_restore": 3,
                    "receipts_immediately_after_restore": 1,
                    "receipts_after_new_command": 2,
                    "old_retries_blocked": 6,
                    "provider_executions": 2,
                    "provider_calls_after_restore": 0,
                    "provider_known": 1,
                    "provider_unknown": 1,
                }
            ),
            flush=True,
        )
