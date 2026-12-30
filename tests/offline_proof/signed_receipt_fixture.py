"""Trusted owner handler; real signed bytes must exist before the mutation can commit."""

from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from typing import Any

import psycopg
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from psycopg import sql
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

SIGNED_SCHEMA = """
CREATE TABLE proof.signed_ack (tenant_id int, operation uuid, envelope bytea NOT NULL
    CHECK(octet_length(envelope) BETWEEN 1 AND 4096), PRIMARY KEY(tenant_id,operation));
ALTER TABLE proof.command_receipt ADD CONSTRAINT signed_ack_required
    FOREIGN KEY(tenant_id,operation) REFERENCES proof.signed_ack(tenant_id,operation)
    DEFERRABLE INITIALLY DEFERRED;
"""
Connection = psycopg.Connection[tuple[Any, ...]]


def encode(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


class AckIssuer:
    """Ephemeral server fixture key; exports only public SPKI and counts actual signing."""

    def __init__(self) -> None:
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.trust = {
            "issuer": "offline-proof-ack-issuer",
            "kid": "ack-key-1",
            "spki": self._key.public_key()
            .public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
            )
            .hex(),
        }
        self.calls = 0

    def issue(self, receipt: dict[str, Any]) -> bytes:
        payload = encode(
            {
                **receipt,
                "protocol_version": 1,
                "kind": "ack",
                "issuer": self.trust["issuer"],
                "kid": self.trust["kid"],
                "algorithm": "ES256",
                "audience": "backoffice-offline",
            }
        )
        self.calls += 1
        r, s = utils.decode_dss_signature(self._key.sign(payload, ec.ECDSA(hashes.SHA256())))
        signature = (r.to_bytes(32) + s.to_bytes(32)).hex()
        return encode(
            {
                "alg": "ES256",
                "kid": self.trust["kid"],
                "payload": payload.decode("ascii"),
                "signature": signature,
            }
        )


def _principal(owner: Connection, actor: Connection) -> tuple[str, int]:
    if (
        owner.info.user != "postgres"
        or actor.info.user not in ("writer_a", "writer_b")
        or owner.info.dbname != actor.info.dbname
    ):
        raise ValueError("Trusted owner and authenticated writer connection required")
    if not owner.autocommit or not actor.autocommit:
        raise ValueError("Autocommit connections required")
    if any(db.info.transaction_status != TransactionStatus.IDLE for db in (owner, actor)):
        raise ValueError("Independent connections required")
    if owner.execute("SELECT session_user").fetchone() != ("postgres",):
        raise ValueError("Owner role was not restored")
    row = actor.execute("SELECT session_user,proof.tenant()").fetchone()
    if row not in (("writer_a", 1), ("writer_b", 2)) or row[0] != actor.info.user:
        raise ValueError("Authenticated principal required")
    return str(row[0]), int(row[1])


def apply_signed(
    owner: Connection,
    actor: Connection,
    supplied: dict[str, Any],
    issuer: AckIssuer | None,
    hook: Callable[[str], None] = lambda _: None,
) -> bytes:
    """Fixture-owner is trusted server authority, never authority claimed in browser fields."""
    command = deepcopy(supplied)
    role, tenant = _principal(owner, actor)
    hook("principal")
    with owner.transaction():
        owner.execute(sql.SQL("SET LOCAL SESSION AUTHORIZATION {}").format(sql.Identifier(role)))
        query = (
            "SELECT proof.apply_entity(%s)"
            if command.get("schema") == "entity-command-proof-v1"
            else "SELECT proof.apply_command(%s)"
        )
        row = owner.execute(query, (Jsonb(command),)).fetchone()
        if row is None or not isinstance(row[0], bytes):
            raise RuntimeError("Missing receipt")
        hook("mutation")
        owner.execute("SET LOCAL SESSION AUTHORIZATION DEFAULT")
        receipt = json.loads(row[0])
        operation = receipt["operation"]
        saved = owner.execute(
            "SELECT envelope FROM proof.signed_ack WHERE tenant_id=%s AND operation=%s",
            (tenant, operation),
        ).fetchone()
        if saved is not None:
            result = bytes(saved[0])
        else:
            if issuer is None:
                raise ValueError("Signer required for a new receipt")
            result = issuer.issue(receipt)
            hook("signed")
            owner.execute(
                "INSERT INTO proof.signed_ack VALUES (%s,%s,%s)", (tenant, operation, result)
            )
            hook("stored")
    return result  # Includes deferred FK/constraint checks and commit, never before.
