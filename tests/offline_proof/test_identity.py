"""Native identity primitives only; transport receipts and admission follow separately."""

from __future__ import annotations

import hashlib
import os
import time
import unittest
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Event
from typing import Any
from unittest.mock import patch
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from tests.offline_proof.admission_fixture import (
    ADMISSION_SCHEMA,
    AdmissionIssuer,
    issue_registered,
    verify_admission,
)
from tests.offline_proof.identity_fixture import (
    IDENTITY_SCHEMA,
    create_customer,
    create_order,
    entity_bytes,
)
from tests.offline_proof.journal_fixture import SCHEMA, connect


def client(number: int) -> str:
    return str(UUID(int=number, version=4))


class IdentityProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.owner, self.a, self.b = (
            self.connection(role) for role in ("postgres", "writer_a", "writer_b")
        )
        self.reset()

    def connection(self, role: str) -> psycopg.Connection[tuple[Any, ...]]:
        db = connect(role)
        self.addCleanup(db.close)
        return db

    def reset(self) -> None:
        self.owner.execute(SCHEMA + IDENTITY_SCHEMA)

    def state(self) -> list[Any]:
        return [
            self.owner.execute(
                sql.SQL("SELECT * FROM proof.{} ORDER BY 1,2").format(sql.Identifier(table))
            ).fetchall()
            for table in ["identity_customer", "identity_order", "identity_map"]
        ]

    def test_existing_mail_is_reused_without_overwrite_and_aliases_remain_tenant_scoped(
        self,
    ) -> None:
        existing = self.owner.execute(
            "INSERT INTO proof.identity_customer(tenant_id,name,email) VALUES (1,'Original','MiXeD@example.invalid') RETURNING id,stable_id"
        ).fetchall()[0]
        first = create_customer(self.a, client(1), "Different", "  mixed@EXAMPLE.invalid  ")
        second = create_customer(self.a, client(2), "Another", "MIXED@example.invalid")
        self.assertEqual(
            (first["server_id"], first["server_uuid"]), (existing[0], str(existing[1]))
        )
        self.assertEqual(
            (second["server_id"], second["server_uuid"]), (existing[0], str(existing[1]))
        )
        self.assertNotEqual(first["client_uuid"], second["client_uuid"])
        self.assertEqual(
            self.a.execute("SELECT name,email FROM proof.identity_customer").fetchall(),
            [("Original", "MiXeD@example.invalid")],
        )
        other = create_customer(self.b, client(1), "Tenant B", "mixed@example.invalid")
        self.assertNotEqual(other["server_uuid"], first["server_uuid"])
        self.assertEqual(
            self.a.execute("SELECT tenant_id FROM proof.identity_map").fetchall(), [(1,), (1,)]
        )
        self.assertEqual(
            self.b.execute("SELECT tenant_id FROM proof.identity_map").fetchall(), [(2,)]
        )
        self.assertEqual([len(rows) for rows in self.state()], [2, 0, 3])

    def test_blank_mail_is_distinct_and_existing_client_cannot_change_kind_or_creation(
        self,
    ) -> None:
        first = create_customer(self.a, client(1), "First", " \t\r\n")
        second = create_customer(self.a, client(2), "Second", "")
        self.assertNotEqual(first["server_uuid"], second["server_uuid"])
        self.assertEqual(
            self.a.execute("SELECT email FROM proof.identity_customer ORDER BY id").fetchall(),
            [("",), ("",)],
        )
        before = self.state()
        self.assertEqual(create_customer(self.a, client(1), "First", " \t\r\n"), first)
        for name, mail in [("Changed", " \t\r\n"), ("First", "other@example.invalid")]:
            with self.assertRaisesRegex(psycopg.Error, "Client identity already bound"):
                create_customer(self.a, client(1), name, mail)
        with self.assertRaisesRegex(psycopg.Error, "Client identity already bound"):
            create_order(self.a, client(1), client(2), 12)
        self.assertEqual(before, self.state())

    def test_order_requires_live_customer_mapping_and_database_fk_rejects_foreign_tenant(
        self,
    ) -> None:
        customer = create_customer(self.a, client(1), "Customer", "customer@example.invalid")
        before = self.state()
        for db, customer_client in [(self.a, client(99)), (self.b, client(1))]:
            with self.assertRaisesRegex(psycopg.Error, "Live customer mapping required"):
                create_order(db, client(2), customer_client, 12)
        with self.assertRaises(psycopg.errors.ForeignKeyViolation):
            self.owner.execute(
                "INSERT INTO proof.identity_order(tenant_id,customer_uuid,value) VALUES (2,%s,12)",
                (customer["server_uuid"],),
            )
        self.assertEqual(before, self.state())
        order = create_order(self.a, client(2), client(1), 12)
        self.assertEqual(order["kind"], "order")
        self.assertEqual(
            self.a.execute("SELECT customer_uuid,value FROM proof.identity_order").fetchall(),
            [(UUID(customer["server_uuid"]), 12)],
        )
        before = self.state()
        self.assertEqual(create_order(self.a, client(2), client(1), 12), order)
        with self.assertRaisesRegex(psycopg.Error, "Live customer mapping required"):
            create_order(self.a, client(3), client(2), 12)
        with self.assertRaisesRegex(psycopg.Error, "Client identity already bound"):
            create_order(self.a, client(2), client(1), 15)
        self.assertEqual(before, self.state())

    def test_deleted_business_object_does_not_delete_mapping_or_rebind_a_reused_numeric_id(
        self,
    ) -> None:
        mapping = create_customer(self.a, client(1), "Original", "original@example.invalid")
        self.owner.execute("DELETE FROM proof.identity_customer")
        saved = self.owner.execute("SELECT * FROM proof.identity_map").fetchall()
        self.owner.execute(
            "INSERT INTO proof.identity_customer(tenant_id,id,name,email) OVERRIDING SYSTEM VALUE VALUES (1,%s,'Replacement','replacement@example.invalid')",
            (mapping["server_id"],),
        )
        before = self.state()
        with self.assertRaisesRegex(psycopg.Error, "Mapped business object missing"):
            create_customer(self.a, client(1), "Original", "original@example.invalid")
        self.assertEqual(before, self.state())
        self.assertEqual(self.owner.execute("SELECT * FROM proof.identity_map").fetchall(), saved)

    def test_invalid_input_and_failure_after_primitive_preserve_business_and_mapping(self) -> None:
        before = self.state()

        def fail() -> None:
            raise RuntimeError("after primitive before commit")

        with self.assertRaises(RuntimeError):
            create_customer(self.a, client(1), "Original", "original@example.invalid", hook=fail)
        self.assertEqual(before, self.state())
        for name, email in [
            ("", "x@example.invalid"),
            ("x" * 81, "x@example.invalid"),
            ("Name", "é@example.invalid"),
            ("Name", "not-an-email"),
        ]:
            with self.assertRaisesRegex(psycopg.Error, "Invalid customer input"):
                create_customer(self.a, client(1), name, email)
        with self.assertRaises(ValueError):
            create_customer(self.owner, client(1), "Owner", "owner@example.invalid")
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.a.execute("DELETE FROM proof.identity_map")
        self.assertEqual(before, self.state())

    def test_uncommitted_email_winner_and_same_client_retry_use_real_distinct_waits(self) -> None:
        second = self.connection("writer_a")
        for same_client in [False, True]:
            self.reset()
            started, release = Event(), Event()

            def hold(start: Event = started, gate: Event = release) -> None:
                start.set()
                if not gate.wait(timeout=2):
                    raise RuntimeError("Proof barrier timed out")

            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(
                    create_customer, self.a, client(1), "Winner", "race@example.invalid", hold
                )
                try:
                    self.assertTrue(started.wait(timeout=1))
                    follower = pool.submit(
                        create_customer,
                        second,
                        client(1 if same_client else 2),
                        "Winner" if same_client else "Follower",
                        "race@example.invalid" if same_client else " RACE@example.invalid ",
                    )
                    limit = time.monotonic() + 1
                    while time.monotonic() < limit:
                        blocked = self.owner.execute(
                            "SELECT pg_blocking_pids(%s)", (second.info.backend_pid,)
                        ).fetchall()[0][0]
                        if self.a.info.backend_pid in blocked:
                            break
                        time.sleep(0.01)
                    else:
                        self.fail("Expected actual database blocking")
                    waits = self.owner.execute(
                        "SELECT locktype FROM pg_locks WHERE pid=%s AND NOT granted",
                        (second.info.backend_pid,),
                    ).fetchall()
                    self.assertIn(("advisory" if same_client else "transactionid",), waits)
                    self.assertEqual([len(rows) for rows in self.state()], [0, 0, 0])
                finally:
                    release.set()
                a, b = first.result(timeout=3), follower.result(timeout=3)
            self.assertEqual(a["server_uuid"], b["server_uuid"])
            self.assertEqual([len(rows) for rows in self.state()], [1, 0, 1 if same_client else 2])
            self.assertEqual(
                self.a.execute("SELECT name FROM proof.identity_customer").fetchall(), [("Winner",)]
            )

    def test_live_identity_is_locked_until_commit_against_concurrent_delete(self) -> None:
        deleter = self.connection("postgres")
        for mode in ["alias", "customer", "order"]:
            self.reset()
            create_customer(self.a, client(1), "Customer", "customer@example.invalid")
            if mode == "order":
                create_order(self.a, client(2), client(1), 12)
            action: Callable[..., dict[str, Any]] = (
                create_order if mode == "order" else create_customer
            )
            args: tuple[Any, ...] = (
                (client(2), client(1), 12)
                if mode == "order"
                else (client(2 if mode == "alias" else 1), "Customer", "customer@example.invalid")
            )
            table = "identity_order" if mode == "order" else "identity_customer"
            started, release = Event(), Event()

            def hold(start: Event = started, gate: Event = release) -> None:
                start.set()
                if not gate.wait(timeout=2):
                    raise RuntimeError("Proof barrier timed out")

            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(action, self.a, *args, hook=hold)
                try:
                    self.assertTrue(started.wait(timeout=1))
                    deletion = pool.submit(
                        deleter.execute,
                        sql.SQL("DELETE FROM proof.{} WHERE tenant_id=1").format(
                            sql.Identifier(table)
                        ),
                    )
                    limit = time.monotonic() + 1
                    while time.monotonic() < limit:
                        blocked = self.owner.execute(
                            "SELECT pg_blocking_pids(%s)", (deleter.info.backend_pid,)
                        ).fetchall()[0][0]
                        if self.a.info.backend_pid in blocked:
                            break
                        time.sleep(0.01)
                    else:
                        self.fail("Delete must wait for the live identity transaction")
                    self.assertFalse(deletion.done())
                finally:
                    release.set()
                self.assertEqual(
                    first.result(timeout=3)["kind"], "order" if mode == "order" else "customer"
                )
                self.assertEqual(deletion.result(timeout=3).rowcount, 1)
            before = self.state()
            with self.assertRaisesRegex(psycopg.Error, "Mapped business object missing"):
                action(self.a, *args)
            self.assertEqual(before, self.state())

    def command(self, kind: str = "customer", /, **updates: Any) -> dict[str, Any]:
        fields: dict[str, Any] = (
            {"name": "Zoë 🥐", "email": " Mixed@example.invalid "}
            if kind == "customer"
            else {
                "customer_client": client(1),
                "predecessor": client(10),
                "value": 12,
            }
        )
        return {
            "schema": "entity-command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": client(20),
            "kind": kind,
            "client_uuid": client(1 if kind == "customer" else 2),
            **fields,
            **updates,
        }

    def test_entity_canonical_bytes_preserve_unicode_original_input_and_predecessor(self) -> None:
        cases = [
            self.command(),
            self.command(name='Quotes " and \\ and \n\t'),
            self.command(name="é" * 80),
            self.command(name="e\u0301"),
            self.command(name="é"),
            self.command(email=""),
            self.command(email="\t \r\n"),
            self.command("order", value=0),
            self.command("order", value=999999999),
            self.command("order", predecessor=client(11)),
            self.command(tenant=999999999, generation=999999999, epoch=999999999),
        ]
        before = self.state()
        for command in cases:
            expected = entity_bytes(command)
            actual, digest = self.owner.execute(
                "SELECT proof.entity_bytes(%s),encode(sha256(proof.entity_bytes(%s)),'hex')",
                (Jsonb(command), Jsonb(command)),
            ).fetchall()[0]
            self.assertEqual(actual, expected)
            self.assertEqual(digest, hashlib.sha256(expected).hexdigest())
            self.assertEqual(entity_bytes(dict(reversed(list(command.items())))), expected)
            self.assertTrue(expected.startswith(b"entity-json-utf8-v1\n{"))
        self.assertIn("Zoë 🥐".encode(), entity_bytes(cases[0]))
        self.assertEqual(
            entity_bytes(cases[0]),
            (
                'entity-json-utf8-v1\n{"actor":"writer_a","client_uuid":"00000000-0000-4000-8000-000000000001",'
                '"email":" Mixed@example.invalid ","epoch":1,"generation":1,"kind":"customer",'
                '"name":"Zoë 🥐","operation":"00000000-0000-4000-8000-000000000014",'
                '"schema":"entity-command-proof-v1","tenant":1,"workspace":"workspace-a"}'
            ).encode(),
        )
        for kind, updates in [
            ("customer", {key: value})
            for key, value in [
                ("tenant", 2),
                ("actor", "writer_b"),
                ("workspace", "workspace-b"),
                ("generation", 2),
                ("epoch", 2),
                ("operation", client(21)),
                ("client_uuid", client(9)),
            ]
        ] + [("order", {"customer_client": client(3)}), ("order", {"value": 15})]:
            changed = self.command(kind, **updates)
            actual = self.owner.execute(
                "SELECT proof.entity_bytes(%s)", (Jsonb(changed),)
            ).fetchall()[0][0]
            self.assertEqual(actual, entity_bytes(changed))
            self.assertNotEqual(
                hashlib.sha256(actual).digest(),
                hashlib.sha256(entity_bytes(self.command(kind))).digest(),
            )
        for changed in [self.command(email="Mixed@example.invalid"), self.command(name="Zoe 🥐")]:
            self.assertNotEqual(entity_bytes(cases[0]), entity_bytes(changed))
        self.assertNotEqual(entity_bytes(cases[3]), entity_bytes(cases[4]))
        self.assertNotEqual(entity_bytes(self.command("order")), entity_bytes(cases[9]))
        self.assertEqual(before, self.state())

    def test_entity_dto_rejects_coercion_unknown_fields_invalid_text_and_dependency(self) -> None:
        invalid: list[Any] = [
            None,
            [],
            {},
            1,
            *[
                self.command(**{key: value})
                for key, value in [
                    ("schema", "command-proof-v1"),
                    ("tenant", 0),
                    ("tenant", True),
                    ("generation", 1.0),
                    ("epoch", 1000000000),
                    ("epoch", "1"),
                    ("actor", "other"),
                    ("workspace", "Workspace"),
                    ("workspace", "bad\x00"),
                    ("operation", client(255).upper()),
                    ("operation", "not-uuid"),
                    ("client_uuid", client(1).replace("4000", "1000")),
                    ("name", ""),
                    ("name", "x" * 81),
                    ("name", "bad\x00"),
                    ("name", "bad\ud800"),
                    ("name", 12),
                    ("email", "é@example.invalid"),
                    ("email", "not-mail"),
                    ("email", "x" * 255),
                    ("email", None),
                    ("extra", 1),
                    ("effect", True),
                    ("value", 12),
                ]
            ],
            self.command("unknown"),
            self.command("order", name="extra"),
            self.command("order", value=True),
            self.command("order", value=-1),
            self.command("order", value=1.0),
            self.command("order", value=1000000000),
            self.command("order", predecessor=client(20)),
            self.command("order", predecessor="not-uuid"),
            self.command("order", customer_client=[]),
        ]
        for kind in ["customer", "order"]:
            command = self.command(kind)
            invalid.extend(
                {key: value for key, value in command.items() if key != missing}
                for missing in command
            )
        before = self.state()
        for command in invalid:
            with self.subTest(command=repr(command)), self.assertRaises(ValueError):
                entity_bytes(command)
            with self.subTest(native=repr(command)), self.assertRaises(psycopg.Error):
                self.owner.execute("SELECT proof.entity_bytes(%s)", (Jsonb(command),))
        self.assertEqual(before, self.state())
        with self.assertRaisesRegex(psycopg.Error, "Invalid entity command"):
            self.owner.execute("SELECT proof.entity_bytes(NULL::jsonb)")

    def test_admission_requires_exact_expected_entity_or_scalar_schema_without_registry_changes(
        self,
    ) -> None:
        self.owner.execute(SCHEMA + ADMISSION_SCHEMA + IDENTITY_SCHEMA)
        now = datetime(2026, 11, 5, tzinfo=UTC)
        self.owner.execute("UPDATE proof.admission_clock SET instant=%s", (now,))
        at = 1793836800000
        context = {
            key: self.command()[key] for key in ["tenant", "actor", "workspace", "generation"]
        }
        issuer = AdmissionIssuer()
        schemas = ["command-proof-v1", "entity-command-proof-v1"]
        for schema in schemas:
            ticket = issue_registered(self.owner, self.a, issuer, command_schema=schema)
            payload = verify_admission(ticket, issuer.trust, context, at, command_schema=schema)
            self.assertEqual(payload["command_schema"], schema)
            self.assertEqual(
                self.owner.execute(
                    "SELECT command_schema FROM proof.admission_ticket WHERE tenant_id=1 AND epoch=%s",
                    (payload["epoch"],),
                ).fetchall(),
                [(schema,)],
            )
            for expected in schemas:
                if expected != schema:
                    with self.assertRaises(ValueError):
                        verify_admission(ticket, issuer.trust, context, at, command_schema=expected)
                valid = self.owner.execute(
                    "SELECT proof.admission_valid(%s,%s)",
                    (
                        Jsonb({**context, "schema": expected, "epoch": payload["epoch"]}),
                        now,
                    ),
                ).fetchall()[0][0]
                self.assertIs(valid, expected == schema)
            if schema != schemas[0]:
                with self.assertRaises(ValueError):
                    verify_admission(ticket, issuer.trust, context, at)

        def registry() -> list[Any]:
            return [
                self.owner.execute(
                    sql.SQL("SELECT * FROM proof.{} ORDER BY 1").format(sql.Identifier(table))
                ).fetchall()
                for table in ["admission_head", "admission_ticket", "command_authority"]
            ]

        before = registry()
        for bad in ["unknown", "", "ENTITY-command-proof-v1"]:
            with self.assertRaises(ValueError):
                issuer.issue(context, 3, at, command_schema=bad)
            with self.assertRaises(ValueError):
                verify_admission(ticket, issuer.trust, context, at, command_schema=bad)
            with self.assertRaises(ValueError):
                issue_registered(self.owner, self.a, issuer, command_schema=bad)
            self.assertEqual(before, registry())
        for schema in schemas:
            other = schemas[1] if schema == schemas[0] else schemas[0]
            wrong = issuer.issue(context, 3, at, command_schema=other)
            with patch.object(issuer, "issue", return_value=wrong), self.assertRaises(ValueError):
                issue_registered(self.owner, self.a, issuer, command_schema=schema)
            self.assertEqual(before, registry())
