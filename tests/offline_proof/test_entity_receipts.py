"""Receipt compatibility and atomic customer acceptance in the isolated proof."""

from __future__ import annotations

import hashlib
import json
import os
import unittest
from typing import Any

import cryptography
import psycopg
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from psycopg import sql
from psycopg.types.json import Jsonb

from tests.offline_proof.admission_fixture import (
    ADMISSION_SCHEMA,
    EXTENDED_SCHEMA,
    AdmissionIssuer,
    apply_extended,
    issue_registered,
)
from tests.offline_proof.command_fixture import COMMAND_SCHEMA
from tests.offline_proof.entity_acceptance_fixture import (
    ENTITY_ACCEPTANCE_SCHEMA,
    ENTITY_RECEIPT_SCHEMA,
)
from tests.offline_proof.identity_fixture import IDENTITY_SCHEMA, entity_bytes
from tests.offline_proof.journal_fixture import SCHEMA, connect
from tests.offline_proof.signed_receipt_fixture import (
    SIGNED_SCHEMA,
    AckIssuer,
    apply_signed,
    encode,
)

OPERATION = "00000000-0000-4000-8000-000000000001"
CLIENT = "00000000-0000-4000-8000-000000000002"
SERVER = "00000000-0000-4000-8000-000000000003"


class EntityReceiptShapeProof(unittest.TestCase):
    def setUp(self) -> None:
        if os.environ.get("OFFLINE_PROOF_REQUIRED") != "1":
            self.skipTest("Isolated runner required; this skip is not evidence")
        self.owner, self.a, self.observer = (
            self.connection(role) for role in ("postgres", "writer_a", "postgres")
        )
        self.owner.execute(SCHEMA + COMMAND_SCHEMA + SIGNED_SCHEMA)
        self.a.execute("INSERT INTO proof.parent(id,tenant_id,value) VALUES (1,1,10)")
        self.command: dict[str, Any] = {
            "schema": "command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": OPERATION,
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
        return [
            self.observer.execute(
                sql.SQL("SELECT * FROM proof.{} ORDER BY 1,2").format(sql.Identifier(table))
            ).fetchall()
            for table in (
                "parent",
                "journal",
                "command_receipt",
                "command_audit",
                "command_intent",
                "signed_ack",
            )
        ]

    def receipt(self, identity: int = 1, kind: str = "customer") -> dict[str, Any]:
        return {
            "schema": "entity-mapping-receipt-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": OPERATION,
            "hash_profile": "entity-json-utf8-v1",
            "request_hash": "ab" * 32,
            "code": "accepted",
            "result": {
                "client_uuid": CLIENT,
                "server_id": str(identity),
                "server_uuid": SERVER,
                "kind": kind,
            },
        }

    def insert(
        self,
        body: bytes | None,
        identity: int = 1,
        revision: int | None = None,
        operation: str = OPERATION,
    ) -> None:
        self.owner.execute(
            "INSERT INTO proof.command_receipt VALUES (1,%s,%s,'writer_a','workspace-a',1,1,%s,%s,%s,'2026-11-05T00:00:00Z')",
            (operation, bytes.fromhex("ab" * 32), identity, revision, body),
        )

    def test_real_scalar_receipt_retry_and_new_acceptance_survive_schema_change(self) -> None:
        issuer = AckIssuer()
        original = apply_signed(self.owner, self.a, self.command, issuer)
        before = self.state()
        self.owner.execute(ENTITY_RECEIPT_SCHEMA)
        self.assertEqual(apply_signed(self.owner, self.a, self.command, None), original)
        self.assertEqual(self.state(), before)
        next_command = {**self.command, "operation": CLIENT, "base_revision": 1, "value": 15}
        second = apply_signed(self.owner, self.a, next_command, issuer)
        self.assertEqual(
            json.loads(json.loads(second)["payload"])["result"],
            {"object_id": 1, "revision": 2, "value": 15},
        )
        self.assertEqual(issuer.calls, 2)
        scalar = json.loads(
            self.owner.execute(
                "SELECT result FROM proof.command_receipt WHERE operation=%s", (CLIENT,)
            ).fetchall()[0][0]
        )
        before_bad = self.state()
        result_changes: list[dict[str, Any]] = [
            {"revision": None},
            {"object_id": "1"},
            {"value": -1},
            {"value": True},
            {"value": None},
            {"extra": 1},
        ]
        for change in result_changes:
            altered = {**scalar, "result": {**scalar["result"], **change}}
            with self.assertRaises(psycopg.errors.CheckViolation):
                self.owner.execute(
                    "UPDATE proof.command_receipt SET result=%s WHERE operation=%s",
                    (encode(altered), CLIENT),
                )
        self.assertEqual(self.state(), before_bad)
        self.assertEqual(
            self.owner.execute(
                "SELECT object_id,revision FROM proof.command_audit ORDER BY operation"
            ).fetchall(),
            [(1, 1), (1, 2)],
        )

    def test_both_mapping_shapes_preserve_bigint_strings_and_never_commit(self) -> None:
        self.owner.execute(ENTITY_RECEIPT_SCHEMA)
        before = self.state()
        for kind in ("customer", "order"):
            for identity in (1, 2147483648, 9007199254740993, 9223372036854775807):
                with (
                    self.subTest(kind=kind, identity=identity),
                    self.owner.transaction(force_rollback=True),
                ):
                    self.insert(encode(self.receipt(identity, kind)), identity)
                    self.owner.execute(
                        "INSERT INTO proof.command_audit VALUES (1,%s,'writer_a',%s,NULL)",
                        (OPERATION, identity),
                    )
                    row = self.owner.execute(
                        "SELECT object_id,revision,result FROM proof.command_receipt"
                    ).fetchall()[0]
                    self.assertEqual(row[:2], (identity, None))
                    self.assertEqual(json.loads(row[2])["result"]["server_id"], str(identity))
                    self.assertEqual(
                        self.owner.execute(
                            "SELECT object_id,revision FROM proof.command_audit"
                        ).fetchone(),
                        (identity, None),
                    )
                    self.assertEqual(self.state(), before)
        self.assertEqual(self.state(), before)

    def test_invalid_mapping_context_types_fields_and_nulls_cannot_enter_receipts(self) -> None:
        self.owner.execute(ENTITY_RECEIPT_SCHEMA)
        good = self.receipt()
        bad: list[Any] = [None, [], {}, True]
        value: Any
        for key in good:
            for value in (None, [], {}, True, 2):
                bad.append({**good, key: value})
            bad.append({k: v for k, v in good.items() if k != key})
        bad.extend(
            [
                {**good, "extra": 1},
                {**good, "schema": "command-receipt-proof-v1"},
                {**good, "hash_profile": "command-json-ascii-v1"},
            ]
        )
        for key in good["result"]:
            for value in (None, [], {}, True, 1, "", "other"):
                bad.append({**good, "result": {**good["result"], key: value}})
            bad.append({**good, "result": {k: v for k, v in good["result"].items() if k != key}})
        for value in ("01", "+1", "1.0", "1e0", " 1", "-1", "2", "9223372036854775808"):
            bad.append({**good, "result": {**good["result"], "server_id": value}})
        bad.append({**good, "result": {**good["result"], "revision": None}})
        before = self.state()
        for value in bad:
            with (
                self.subTest(value=value),
                self.assertRaises(psycopg.errors.CheckViolation) as rejected,
                self.owner.transaction(),
            ):
                self.insert(json.dumps(value).encode())
            self.assertEqual(rejected.exception.diag.constraint_name, "receipt_family_shape")
        for body, identity, revision in (
            (None, 1, None),
            (encode(good), 1, 1),
            (encode(self.receipt(0)), 0, None),
            (encode(self.receipt(-1)), -1, None),
        ):
            error = (
                psycopg.errors.NotNullViolation if body is None else psycopg.errors.CheckViolation
            )
            with self.assertRaises(error), self.owner.transaction():
                self.insert(body, identity, revision)
        self.assertEqual(self.state(), before)

    def test_raw_duplicate_keys_bad_utf8_and_non_json_are_rejected_before_jsonb_normalization(
        self,
    ) -> None:
        self.owner.execute(ENTITY_RECEIPT_SCHEMA)
        body = encode(self.receipt())
        bad = [
            b"",
            b"{",
            b"\xff",
            b" " * 4097 + body,
            body.replace(b'"schema":', b'"schema":"entity-mapping-receipt-proof-v1","schema":'),
            body.replace(
                b'"client_uuid":', b'"client_uuid":"' + CLIENT.encode() + b'","client_\\u0075uid":'
            ),
            body.replace(b'"kind":"customer"', b'"kind":"customer","kind":"customer"'),
        ]
        before = self.state()
        for value in bad:
            error = (
                psycopg.errors.CharacterNotInRepertoire
                if value == b"\xff"
                else psycopg.errors.CheckViolation
            )
            with (
                self.subTest(body=value[:80]),
                self.assertRaises(error),
                self.owner.transaction(),
            ):
                self.insert(value)
        self.assertEqual(self.state(), before)

    def test_families_share_operation_namespace_and_unsigned_entity_row_cannot_commit(self) -> None:
        apply_signed(self.owner, self.a, self.command, AckIssuer())
        self.owner.execute(ENTITY_RECEIPT_SCHEMA)
        before = self.state()
        with self.assertRaises(psycopg.errors.UniqueViolation), self.owner.transaction():
            self.insert(encode(self.receipt()))
        with (
            self.assertRaises(psycopg.errors.ForeignKeyViolation) as missing,
            self.owner.transaction(),
        ):
            self.insert(encode({**self.receipt(), "operation": CLIENT}), operation=CLIENT)
            self.owner.execute("SET CONSTRAINTS proof.signed_ack_required IMMEDIATE")
        self.assertEqual(missing.exception.diag.constraint_name, "signed_ack_required")
        self.assertEqual(self.state(), before)
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
            self.a.execute(
                "INSERT INTO proof.command_audit VALUES (1,%s,'writer_a',1,NULL)", (OPERATION,)
            )

    def test_scalar_revision_and_extended_evidence_requirements_remain_enforced(self) -> None:
        self.owner.execute(
            SCHEMA + ADMISSION_SCHEMA + SIGNED_SCHEMA + ENTITY_RECEIPT_SCHEMA + EXTENDED_SCHEMA
        )
        self.a.execute("INSERT INTO proof.parent(id,tenant_id,value) VALUES (1,1,10)")
        issue_registered(self.owner, self.a, AdmissionIssuer())
        issuer = AckIssuer()
        first = apply_extended(self.owner, self.a, self.command, issuer, b"recovery")
        self.assertTrue(first["extended_available"])
        self.assertEqual(apply_extended(self.owner, self.a, self.command, None, None), first)
        before = self.state()
        with self.assertRaises(psycopg.errors.CheckViolation):
            self.owner.execute("UPDATE proof.command_receipt SET revision=NULL")
        next_command = {**self.command, "operation": CLIENT, "base_revision": 1}
        with self.assertRaisesRegex(psycopg.Error, "Extended evidence required"):
            apply_signed(self.owner, self.a, next_command, issuer)

        def wrong_reference(stage: str) -> None:
            if stage == "stored":
                self.owner.execute(
                    "UPDATE proof.extended_evidence SET base_reference='{}' WHERE operation=%s",
                    (CLIENT,),
                )

        with self.assertRaisesRegex(psycopg.Error, "Extended evidence required"):
            apply_extended(self.owner, self.a, next_command, issuer, b"recovery", wrong_reference)
        self.assertEqual(self.state(), before)
        self.assertEqual(
            self.owner.execute("SELECT count(*) FROM proof.extended_evidence").fetchone(), (1,)
        )

    def test_original_integer_lexemes_are_required_before_jsonb_normalization(self) -> None:
        self.owner.execute(ENTITY_RECEIPT_SCHEMA)
        original = encode(self.receipt())
        for key in ("tenant", "generation", "epoch"):
            for number in (b"1.0", b"1e0", b"1.0000000000000001"):
                raw = original.replace(
                    ('"' + key + '":1').encode(), ('"' + key + '":').encode() + number
                )
                with (
                    self.subTest(key=key, number=number),
                    self.assertRaises(psycopg.errors.CheckViolation),
                    self.owner.transaction(force_rollback=True),
                ):
                    self.insert(raw)
        apply_signed(self.owner, self.a, self.command, AckIssuer())
        scalar = encode(
            json.loads(
                self.owner.execute("SELECT result FROM proof.command_receipt").fetchall()[0][0]
            )
        )
        before = self.state()
        for key, value in (
            ("tenant", 1),
            ("generation", 1),
            ("epoch", 1),
            ("object_id", 1),
            ("revision", 1),
            ("value", 12),
        ):
            token = ('"' + key + '":' + str(value)).encode()
            for suffix in (b".0", b"e0", b".0000000000000001"):
                raw = scalar.replace(token, token + suffix)
                with (
                    self.subTest(key=key, suffix=suffix),
                    self.assertRaises(psycopg.errors.CheckViolation),
                    self.owner.transaction(force_rollback=True),
                ):
                    self.owner.execute("UPDATE proof.command_receipt SET result=%s", (raw,))
        self.assertEqual(self.state(), before)


class CustomerAcceptanceProof(unittest.TestCase):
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
        )
        self.owner.execute("UPDATE proof.admission_clock SET instant='2026-11-05T12:00:00Z'")
        self.issuer = AckIssuer()
        for db in (self.a, self.b):
            issue_registered(
                self.owner, db, AdmissionIssuer(), command_schema="entity-command-proof-v1"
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
            "name": "Zoë 🥐",
            "email": "customer@example.invalid",
        }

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

    def test_signed_unicode_customer_mapping_keeps_bigint_and_retry_after_business_delete(
        self,
    ) -> None:
        self.owner.execute(
            "ALTER SEQUENCE proof.identity_customer_id_seq RESTART WITH 9007199254740993"
        )
        ack = apply_signed(self.owner, self.a, self.command, self.issuer)
        envelope = json.loads(ack)
        payload = json.loads(envelope["payload"])
        public = serialization.load_der_public_key(bytes.fromhex(self.issuer.trust["spki"]))
        self.assertIsInstance(public, ec.EllipticCurvePublicKey)
        raw = bytes.fromhex(envelope["signature"])
        assert isinstance(public, ec.EllipticCurvePublicKey)
        public.verify(
            utils.encode_dss_signature(
                int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")
            ),
            envelope["payload"].encode(),
            ec.ECDSA(hashes.SHA256()),
        )
        self.assertEqual(payload["schema"], "entity-mapping-receipt-proof-v1")
        self.assertEqual(payload["hash_profile"], "entity-json-utf8-v1")
        self.assertEqual(
            payload["request_hash"], hashlib.sha256(entity_bytes(self.command)).hexdigest()
        )
        stored = self.owner.execute(
            "SELECT object_id,revision,result FROM proof.command_receipt"
        ).fetchall()[0]
        result = json.loads(stored[2])["result"]
        self.assertEqual(payload["result"], result)
        self.assertEqual(
            result,
            {
                "client_uuid": CLIENT,
                "kind": "customer",
                "server_id": "9007199254740993",
                "server_uuid": str(self.state()[0][0][2]),
            },
        )
        self.assertEqual(stored[:2], (9007199254740993, None))
        self.assertEqual([len(rows) for rows in self.state()], [1, 0, 1, 1, 1, 1, 0])
        self.owner.execute("DELETE FROM proof.identity_customer")
        self.owner.execute(
            "UPDATE proof.command_authority SET workspace_open=false WHERE tenant_id=1"
        )
        self.owner.execute("UPDATE proof.admission_clock SET instant='2026-12-06T12:00:00Z'")
        before = self.state()
        self.assertEqual(apply_signed(self.owner, self.a, self.command, None), ack)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.issuer.calls, 1)

    def test_existing_email_gets_new_alias_without_overwrite_and_tenants_remain_separate(
        self,
    ) -> None:
        self.owner.execute(
            "INSERT INTO proof.identity_customer(tenant_id,name,email) VALUES (1,'Original','MiXeD@example.invalid')"
        )
        first = {**self.command, "email": " mixed@example.invalid "}
        one = json.loads(
            json.loads(apply_signed(self.owner, self.a, first, self.issuer))["payload"]
        )["result"]
        second = {**first, "operation": SERVER, "client_uuid": SERVER, "name": "Other name"}
        two = json.loads(
            json.loads(apply_signed(self.owner, self.a, second, self.issuer))["payload"]
        )["result"]
        self.assertEqual(one["server_uuid"], two["server_uuid"])
        self.assertEqual(
            self.a.execute("SELECT name,email FROM proof.identity_customer").fetchall(),
            [("Original", "MiXeD@example.invalid")],
        )
        other = {**first, "tenant": 2, "actor": "writer_b", "workspace": "workspace-b"}
        three = json.loads(
            json.loads(apply_signed(self.owner, self.b, other, self.issuer))["payload"]
        )["result"]
        self.assertNotEqual(one["server_uuid"], three["server_uuid"])
        self.assertEqual(
            self.a.execute("SELECT tenant_id FROM proof.identity_map").fetchall(), [(1,), (1,)]
        )
        self.assertEqual(
            self.b.execute("SELECT tenant_id FROM proof.identity_map").fetchall(), [(2,)]
        )
        self.assertEqual([len(rows) for rows in self.state()], [2, 0, 3, 3, 3, 3, 0])

    def test_changed_retry_existing_client_and_missing_predecessor_leave_no_partial_rows(
        self,
    ) -> None:
        apply_signed(self.owner, self.a, self.command, self.issuer)
        before = self.state()
        for change, message in (
            ({"email": " CUSTOMER@example.invalid "}, "Changed retry"),
            ({"name": "Changed"}, "Changed retry"),
            ({"operation": SERVER}, "Client identity already bound"),
        ):
            with self.subTest(change=change), self.assertRaisesRegex(psycopg.Error, message):
                apply_signed(self.owner, self.a, {**self.command, **change}, self.issuer)
        order = {key: value for key, value in self.command.items() if key not in ("name", "email")}
        order.update(
            kind="order",
            operation=SERVER,
            client_uuid=SERVER,
            customer_client=CLIENT,
            predecessor="00000000-0000-4000-8000-000000000009",
            value=12,
        )
        with self.assertRaisesRegex(psycopg.Error, "Accepted customer predecessor required"):
            apply_signed(self.owner, self.a, order, self.issuer)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.issuer.calls, 1)

    def test_current_principal_authority_and_admission_schema_guard_known_and_new_operations(
        self,
    ) -> None:
        apply_signed(self.owner, self.a, self.command, self.issuer)
        before = self.state()
        unknown = {**self.command, "operation": SERVER, "client_uuid": SERVER}
        for command in (self.command, unknown):
            with self.assertRaisesRegex(psycopg.Error, "Invalid entity scope"):
                apply_signed(self.owner, self.b, command, self.issuer)
            for change in (
                {"tenant": 2},
                {"actor": "writer_b"},
                {"workspace": "other"},
                {"generation": 2},
            ):
                with self.assertRaises(psycopg.Error):
                    apply_signed(self.owner, self.a, {**command, **change}, self.issuer)
            changes: list[tuple[str, Any]] = [
                ("allowed", False),
                ("session_expires", "2026-11-05T12:00:00Z"),
                ("generation", 2),
                ("actor", "writer_b"),
                ("workspace", "other"),
            ]
            for field, value in changes:
                self.owner.execute(
                    sql.SQL("UPDATE proof.command_authority SET {}=%s WHERE tenant_id=1").format(
                        sql.Identifier(field)
                    ),
                    (value,),
                )
                try:
                    with self.assertRaisesRegex(psycopg.Error, "Current authority rejected"):
                        apply_signed(self.owner, self.a, command, self.issuer)
                finally:
                    self.owner.execute(
                        "UPDATE proof.command_authority SET allowed=true,session_expires='2100-01-01',generation=1,actor='writer_a',workspace='workspace-a' WHERE tenant_id=1"
                    )
        issue_registered(self.owner, self.a, AdmissionIssuer())
        with self.assertRaisesRegex(psycopg.Error, "Expired entity admission"):
            apply_signed(self.owner, self.a, {**unknown, "epoch": 2}, self.issuer)
        self.assertEqual(self.state(), before)
        apply_signed(
            self.owner, self.a, unknown, self.issuer
        )  # Original still-valid epoch remains valid.

    def test_errors_after_mutation_signing_and_ack_insert_roll_back_all_entity_rows(self) -> None:
        before = self.state()
        for failure in ("mutation", "signed", "stored"):

            def stop(stage: str, selected: str = failure) -> None:
                self.assertEqual(
                    self.state(), before
                )  # Independent observer throughout transaction.
                if stage == selected:
                    raise RuntimeError("injected failure")

            with self.assertRaisesRegex(RuntimeError, "injected failure"):
                apply_signed(self.owner, self.a, self.command, self.issuer, stop)
            self.assertEqual(self.state(), before)
        with self.assertRaisesRegex(ValueError, "Signer required"):
            apply_signed(self.owner, self.a, self.command, None)
        self.assertEqual(self.state(), before)

    def test_unsigned_writer_cannot_commit_and_standalone_identity_wrappers_are_closed(
        self,
    ) -> None:
        before = self.state()
        with self.assertRaises(psycopg.errors.ForeignKeyViolation) as missing, self.a.transaction():
            self.a.execute("SELECT proof.apply_entity(%s)", (Jsonb(self.command),))
        self.assertEqual(missing.exception.diag.constraint_name, "signed_ack_required")
        for query, params in (
            ("SELECT proof.create_identity_customer(%s,'Name','')", (CLIENT,)),
            ("SELECT proof.create_identity_order(%s,%s,12)", (SERVER, CLIENT)),
        ):
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                self.a.execute(query, params)
        self.assertEqual(self.state(), before)

    def test_scalar_and_entity_commands_share_exactly_one_operation_namespace(self) -> None:
        apply_signed(self.owner, self.a, self.command, self.issuer)
        scalar = {
            "schema": "command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 1,
            "operation": OPERATION,
            "object_id": 1,
            "base_revision": 0,
            "value": 12,
            "effect": False,
        }
        before = self.state()
        with self.assertRaisesRegex(psycopg.Error, "Changed retry"):
            apply_signed(self.owner, self.a, scalar, self.issuer)
        self.assertEqual(self.state(), before)
        self.a.execute("INSERT INTO proof.parent(id,tenant_id,value) VALUES (1,1,10)")
        issue_registered(self.owner, self.a, AdmissionIssuer())
        apply_signed(self.owner, self.a, {**scalar, "operation": SERVER, "epoch": 2}, self.issuer)
        before = self.state()
        with self.assertRaisesRegex(psycopg.Error, "Changed retry"):
            apply_signed(self.owner, self.a, {**self.command, "operation": SERVER}, self.issuer)
        self.assertEqual(self.state(), before)


class OrderAcceptanceProof(unittest.TestCase):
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
        )
        self.owner.execute("UPDATE proof.admission_clock SET instant='2026-11-05T12:00:00Z'")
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
            "operation": OPERATION,
            "kind": "customer",
            "client_uuid": CLIENT,
            "name": "Customer",
            "email": "customer@example.invalid",
        }
        self.order = {k: v for k, v in self.customer.items() if k not in ("name", "email")}
        self.order.update(
            kind="order",
            operation=SERVER,
            client_uuid=self.identity(4),
            customer_client=CLIENT,
            predecessor=OPERATION,
            value=12,
        )

    def identity(self, number: int) -> str:
        return f"00000000-0000-4000-8000-{number:012d}"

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

    def test_order_commits_mapping_audit_and_blocked_intent_once_then_retries_after_delete(
        self,
    ) -> None:
        self.owner.execute(
            "ALTER SEQUENCE proof.identity_customer_id_seq RESTART WITH 9007199254740993"
        )
        self.owner.execute(
            "ALTER SEQUENCE proof.identity_order_id_seq RESTART WITH 9223372036854775807"
        )
        customer_command = {**self.customer, "name": "Zoë 🥐", "email": " MiXeD@example.invalid\t"}
        customer_ack = apply_signed(self.owner, self.a, customer_command, self.issuer)
        customer = json.loads(json.loads(customer_ack)["payload"])["result"]
        self.assertEqual(customer["server_id"], "9007199254740993")
        ack = apply_signed(self.owner, self.a, self.order, self.issuer)
        payload = json.loads(json.loads(ack)["payload"])
        result = payload["result"]
        self.assertEqual(
            payload["request_hash"], hashlib.sha256(entity_bytes(self.order)).hexdigest()
        )
        self.assertEqual(
            result,
            {
                "kind": "order",
                "client_uuid": self.identity(4),
                "server_id": "9223372036854775807",
                "server_uuid": str(self.state()[1][0][2]),
            },
        )
        self.assertEqual(str(self.state()[1][0][3]), customer["server_uuid"])
        self.assertEqual(self.state()[1][0][4], 12)
        self.assertEqual([len(rows) for rows in self.state()], [1, 1, 2, 2, 2, 2, 1])
        intent = self.state()[6][0]
        self.assertEqual(
            intent[2:],
            (
                {
                    "kind": "proof-order-effect",
                    "object_id": "9223372036854775807",
                    "server_uuid": result["server_uuid"],
                },
                "blocked",
            ),
        )
        before = self.state()
        self.assertEqual(apply_signed(self.owner, self.a, self.order, None), ack)
        self.assertEqual(before, self.state())
        registered = self.owner.execute(
            "SELECT ticket,trust,issued_ms FROM proof.admission_ticket WHERE tenant_id=1 AND epoch=1"
        ).fetchall()[0]
        commands = [customer_command, self.order]
        envelopes = [customer_ack.hex(), ack.hex()]

        def command_hex(command: dict[str, Any]) -> str:
            raw = self.owner.execute("SELECT proof.entity_bytes(%s)", (Jsonb(command),)).fetchall()[
                0
            ][0]
            self.assertEqual(raw, entity_bytes(command))
            return bytes(raw).hex()

        command_hexes = [command_hex(command) for command in commands]
        for command, raw_hex, envelope_hex in zip(commands, command_hexes, envelopes, strict=True):
            self.assertEqual(
                self.owner.execute(
                    "SELECT request_hash FROM proof.command_receipt WHERE tenant_id=1 AND operation=%s",
                    (command["operation"],),
                ).fetchone(),
                (hashlib.sha256(bytes.fromhex(raw_hex)).digest(),),
            )
            self.assertEqual(
                self.owner.execute(
                    "SELECT envelope FROM proof.signed_ack WHERE tenant_id=1 AND operation=%s",
                    (command["operation"],),
                ).fetchone(),
                (bytes.fromhex(envelope_hex),),
            )
        variants = [
            (
                "emoji80",
                {
                    **customer_command,
                    "name": "🥐" * 80,
                    "email": "\x1c\t MiXeD@example.invalid \x1f",
                },
            ),
            (
                "controls",
                {**customer_command, "name": '"\\\b\t\n\f\r\x1f\u2028\u2029', "email": ""},
            ),
            (
                "nfd",
                dict(
                    reversed({**customer_command, "name": "e\u0301", "email": " \t\x1d "}.items())
                ),
            ),
            ("nfc", {**customer_command, "name": "é", "email": " \t\x1d "}),
            ("order-zero", {**self.order, "value": 0}),
            ("order-max", {**self.order, "value": 999999999}),
        ]
        public = {
            "cryptography": cryptography.__version__,
            "trust": self.issuer.trust,
            "context": {
                key: customer_command[key] for key in ("tenant", "actor", "workspace", "generation")
            },
            "now": registered[2],
            "admission_trust": registered[1],
            "ticket": bytes(registered[0]).hex(),
            "commands": commands,
            "command_hex": command_hexes,
            "envelopes": envelopes,
            "byte_vectors": [
                {"id": key, "command": command, "command_hex": command_hex(command)}
                for key, command in variants
            ],
        }
        self.owner.execute("DELETE FROM proof.identity_order")
        self.owner.execute("DELETE FROM proof.identity_customer")
        self.owner.execute(
            "UPDATE proof.command_authority SET workspace_open=false WHERE tenant_id=1"
        )
        self.owner.execute("DELETE FROM proof.admission_ticket")
        before = self.state()
        self.assertEqual(apply_signed(self.owner, self.a, self.order, None), ack)
        self.assertEqual(before, self.state())
        self.assertEqual(self.issuer.calls, 2)
        print("C14D_PUBLIC_FIXTURE", json.dumps(public), flush=True)

    def test_aliases_of_same_customer_cannot_swap_predecessors_and_mapping_identity_must_match(
        self,
    ) -> None:
        apply_signed(self.owner, self.a, self.customer, self.issuer)
        alias = {**self.customer, "operation": self.identity(5), "client_uuid": self.identity(6)}
        apply_signed(self.owner, self.a, alias, self.issuer)
        before = self.state()
        for order in (
            {**self.order, "customer_client": self.identity(6)},
            {**self.order, "predecessor": self.identity(5)},
        ):
            with self.assertRaisesRegex(psycopg.Error, "Accepted customer predecessor required"):
                apply_signed(self.owner, self.a, order, self.issuer)
        original_id, original_uuid = self.owner.execute(
            "SELECT server_id,server_uuid FROM proof.identity_map WHERE tenant_id=1 AND client_uuid=%s",
            (CLIENT,),
        ).fetchall()[0]
        changes: list[tuple[str, Any, Any]] = [
            ("server_id", original_id + 1, original_id),
            ("server_uuid", SERVER if str(original_uuid) != SERVER else CLIENT, original_uuid),
        ]
        for field, value, original in changes:
            self.owner.execute(
                sql.SQL(
                    "UPDATE proof.identity_map SET {}=%s WHERE tenant_id=1 AND client_uuid=%s"
                ).format(sql.Identifier(field)),
                (value, CLIENT),
            )
            try:
                with self.assertRaisesRegex(
                    psycopg.Error, "Accepted customer predecessor required"
                ):
                    apply_signed(self.owner, self.a, self.order, self.issuer)
            finally:
                self.owner.execute(
                    sql.SQL(
                        "UPDATE proof.identity_map SET {}=%s WHERE tenant_id=1 AND client_uuid=%s"
                    ).format(sql.Identifier(field)),
                    (original, CLIENT),
                )
        self.assertEqual(before, self.state())
        valid = {**self.order, "customer_client": self.identity(6), "predecessor": self.identity(5)}
        apply_signed(self.owner, self.a, valid, self.issuer)

    def test_rolled_back_customer_cannot_be_predecessor_and_independent_chain_can_continue(
        self,
    ) -> None:
        def failed_customer(stage: str) -> None:
            if stage == "stored":
                raise RuntimeError("customer rolled back")

        before = self.state()
        with self.assertRaisesRegex(RuntimeError, "customer rolled back"):
            apply_signed(self.owner, self.a, self.customer, self.issuer, failed_customer)
        self.assertEqual(before, self.state())
        with self.assertRaisesRegex(psycopg.Error, "Accepted customer predecessor required"):
            apply_signed(self.owner, self.a, self.order, self.issuer)
        self.assertEqual(before, self.state())
        other = {**self.customer, "operation": self.identity(5), "client_uuid": self.identity(6)}
        apply_signed(self.owner, self.a, other, self.issuer)
        apply_signed(
            self.owner,
            self.a,
            {**self.order, "customer_client": self.identity(6), "predecessor": self.identity(5)},
            self.issuer,
        )
        self.assertEqual([len(rows) for rows in self.state()], [1, 1, 2, 2, 2, 2, 1])

    def test_predecessor_schema_tenant_workspace_and_generation_are_not_interchangeable(
        self,
    ) -> None:
        apply_signed(self.owner, self.a, self.customer, self.issuer)
        apply_signed(self.owner, self.a, self.order, self.issuer)
        foreign = {
            **self.customer,
            "tenant": 2,
            "actor": "writer_b",
            "workspace": "workspace-b",
            "operation": self.identity(5),
        }
        apply_signed(self.owner, self.b, foreign, self.issuer)
        self.a.execute("INSERT INTO proof.parent(id,tenant_id,value) VALUES (1,1,10)")
        issue_registered(self.owner, self.a, AdmissionIssuer())
        scalar = {
            "schema": "command-proof-v1",
            "tenant": 1,
            "actor": "writer_a",
            "workspace": "workspace-a",
            "generation": 1,
            "epoch": 2,
            "operation": self.identity(6),
            "object_id": 1,
            "base_revision": 0,
            "value": 12,
            "effect": False,
        }
        apply_signed(self.owner, self.a, scalar, self.issuer)
        candidate = {**self.order, "operation": self.identity(7), "client_uuid": self.identity(8)}
        before = self.state()
        for predecessor in (SERVER, self.identity(5), self.identity(6), self.identity(9)):
            with self.assertRaisesRegex(psycopg.Error, "Accepted customer predecessor required"):
                apply_signed(
                    self.owner, self.a, {**candidate, "predecessor": predecessor}, self.issuer
                )
        for field, value in (("workspace", "workspace-new"), ("generation", 2)):
            self.owner.execute(
                sql.SQL("UPDATE proof.command_authority SET {}=%s WHERE tenant_id=1").format(
                    sql.Identifier(field)
                ),
                (value,),
            )
            ticket = issue_registered(
                self.owner, self.a, AdmissionIssuer(), command_schema="entity-command-proof-v1"
            )
            epoch = json.loads(json.loads(ticket)["payload"])["epoch"]
            with self.assertRaisesRegex(psycopg.Error, "Accepted customer predecessor required"):
                apply_signed(
                    self.owner, self.a, {**candidate, field: value, "epoch": epoch}, self.issuer
                )
            self.owner.execute(
                "UPDATE proof.command_authority SET workspace='workspace-a',generation=1 WHERE tenant_id=1"
            )
        self.assertEqual(before, self.state())

    def test_old_customer_admission_can_expire_and_disappear_before_new_order_epoch(self) -> None:
        apply_signed(self.owner, self.a, self.customer, self.issuer)
        self.owner.execute("UPDATE proof.admission_clock SET instant='2026-12-06T12:00:00Z'")
        ticket = issue_registered(
            self.owner, self.a, AdmissionIssuer(), command_schema="entity-command-proof-v1"
        )
        epoch = json.loads(json.loads(ticket)["payload"])["epoch"]
        self.owner.execute("DELETE FROM proof.admission_ticket WHERE tenant_id=1 AND epoch=1")
        apply_signed(self.owner, self.a, {**self.order, "epoch": epoch}, self.issuer)
        self.assertEqual([len(rows) for rows in self.state()], [1, 1, 2, 2, 2, 2, 1])

    def test_order_failures_preserve_customer_and_numeric_id_reuse_cannot_replace_stable_identity(
        self,
    ) -> None:
        apply_signed(self.owner, self.a, self.customer, self.issuer)
        before = self.state()
        for selected in ("mutation", "stored"):

            def stop(stage: str, failure: str = selected) -> None:
                self.assertEqual(self.state(), before)
                if stage == failure:
                    raise RuntimeError("order rollback")

            with self.assertRaisesRegex(RuntimeError, "order rollback"):
                apply_signed(self.owner, self.a, self.order, self.issuer, stop)
            self.assertEqual(before, self.state())
        self.owner.execute("DELETE FROM proof.identity_customer")
        self.owner.execute(
            "INSERT INTO proof.identity_customer(tenant_id,id,name,email) OVERRIDING SYSTEM VALUE VALUES (1,1,'Replacement','replacement@example.invalid')"
        )
        before = self.state()
        with self.assertRaisesRegex(psycopg.Error, "Live customer mapping required"):
            apply_signed(self.owner, self.a, self.order, self.issuer)
        self.assertEqual(before, self.state())
