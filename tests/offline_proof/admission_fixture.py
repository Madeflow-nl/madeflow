"""Synthetic signed admission and permanent acknowledgement evidence."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from psycopg.types.json import Jsonb

from tests.offline_proof.command_fixture import COMMAND_SCHEMA
from tests.offline_proof.signed_receipt_fixture import (
    AckIssuer,
    Connection,
    _principal,
    apply_signed,
    encode,
)

DURATION = 30 * 86400 * 1000
MAX_SAFE = 9007199254740991
COMMAND_SCHEMAS = ("command-proof-v1", "entity-command-proof-v1")
CONTEXT = {"tenant", "actor", "workspace", "generation"}
FIELDS = CONTEXT | {
    "schema",
    "protocol_version",
    "kind",
    "issuer",
    "kid",
    "algorithm",
    "audience",
    "epoch",
    "command_schema",
    "issued_at",
    "expires_at",
}


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid admission proof")


def _int(value: Any, low: int = 0, high: int = MAX_SAFE) -> bool:
    return type(value) is int and low <= value <= high


def _context(value: dict[str, Any]) -> None:
    _require(set(value) == CONTEXT)
    _require(_int(value["tenant"], 1, 999999999) and _int(value["generation"], 1, 999999999))
    _require(value["actor"] in ("writer_a", "writer_b"))
    _require(
        type(value["workspace"]) is str
        and re.fullmatch(r"[a-z0-9-]{1,80}", value["workspace"]) is not None
    )


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def _payload(
    payload: Any, trust: dict[str, str], expected: dict[str, Any], command_schema: str
) -> None:
    _require(type(payload) is dict and set(payload) == FIELDS)
    _require(
        payload["schema"] == "admission-proof-v1"
        and type(payload["protocol_version"]) is int
        and payload["protocol_version"] == 1
    )
    _require(
        payload["kind"] == "admission"
        and payload["algorithm"] == "ES256"
        and payload["audience"] == "backoffice-offline"
    )
    _require(payload["issuer"] == trust["issuer"] and payload["kid"] == trust["kid"])
    _require(
        all(
            payload[key] == expected[key] and type(payload[key]) is type(expected[key])
            for key in CONTEXT
        )
    )
    _require(
        type(command_schema) is str
        and command_schema in COMMAND_SCHEMAS
        and payload["command_schema"] == command_schema
        and _int(payload["epoch"], 1, 999999999)
    )
    _require(_int(payload["issued_at"], 0, MAX_SAFE - DURATION) and _int(payload["expires_at"]))
    _require(payload["expires_at"] == payload["issued_at"] + DURATION)


class AdmissionIssuer:
    """Trusted fixture issuer with its own key and message kind; public SPKI only."""

    def __init__(self) -> None:
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.trust = {
            "issuer": "offline-proof-admission-issuer",
            "kid": "admission-key-1",
            "spki": self._key.public_key()
            .public_bytes(
                serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
            )
            .hex(),
        }

    def _sign(self, payload: str) -> bytes:
        r, s = utils.decode_dss_signature(
            self._key.sign(payload.encode("utf8"), ec.ECDSA(hashes.SHA256()))
        )
        return encode(
            {
                "alg": "ES256",
                "kid": self.trust["kid"],
                "payload": payload,
                "signature": (r.to_bytes(32) + s.to_bytes(32)).hex(),
            }
        )

    def issue(
        self,
        supplied: dict[str, Any],
        epoch: int,
        issued_at: int,
        *,
        command_schema: str = "command-proof-v1",
    ) -> bytes:
        context = deepcopy(supplied)
        _context(context)
        payload = {
            **context,
            "schema": "admission-proof-v1",
            "protocol_version": 1,
            "kind": "admission",
            "issuer": self.trust["issuer"],
            "kid": self.trust["kid"],
            "algorithm": "ES256",
            "audience": "backoffice-offline",
            "epoch": epoch,
            "command_schema": command_schema,
            "issued_at": issued_at,
            "expires_at": issued_at + DURATION,
        }
        _payload(payload, self.trust, context, command_schema)
        return self._sign(encode(payload).decode("ascii"))


def verify_admission(
    ticket: bytes,
    trust: dict[str, str],
    expected: dict[str, Any],
    now: int,
    *,
    command_schema: str = "command-proof-v1",
) -> dict[str, Any]:
    """Exact signed bytes and elapsed UTC milliseconds; not an access lease."""
    try:
        trust, expected = deepcopy(trust), deepcopy(expected)
        _context(expected)
        _require(_int(now) and type(ticket) is bytes and len(ticket) <= 4096)
        _require(set(trust) == {"issuer", "kid", "spki"})
        _require(
            trust["issuer"] == "offline-proof-admission-issuer"
            and trust["kid"] == "admission-key-1"
        )
        _require(
            type(trust["spki"]) is str and re.fullmatch(r"[a-f0-9]{182}", trust["spki"]) is not None
        )
        envelope = json.loads(ticket, object_pairs_hook=_unique)
        _require(type(envelope) is dict and set(envelope) == {"alg", "kid", "payload", "signature"})
        _require(envelope["alg"] == "ES256" and envelope["kid"] == trust["kid"])
        _require(type(envelope["payload"]) is str and len(envelope["payload"].encode()) <= 4096)
        _require(
            type(envelope["signature"]) is str
            and re.fullmatch(r"[a-f0-9]{128}", envelope["signature"]) is not None
        )
        public = serialization.load_der_public_key(bytes.fromhex(trust["spki"]))
        _require(
            isinstance(public, ec.EllipticCurvePublicKey) and isinstance(public.curve, ec.SECP256R1)
        )
        if not isinstance(public, ec.EllipticCurvePublicKey):
            raise ValueError("EC key required")
        raw = bytes.fromhex(envelope["signature"])
        public.verify(
            utils.encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:])),
            envelope["payload"].encode(),
            ec.ECDSA(hashes.SHA256()),
        )
        payload: dict[str, Any] = json.loads(envelope["payload"], object_pairs_hook=_unique)
        _payload(payload, trust, expected, command_schema)
        _require(payload["issued_at"] <= now < payload["expires_at"])
        return payload
    except (ValueError, TypeError, KeyError, InvalidSignature) as error:
        raise ValueError("Invalid admission proof") from error


REGISTRY_SCHEMA = """
CREATE TABLE proof.admission_clock(singleton bool PRIMARY KEY CHECK(singleton), instant timestamptz);
INSERT INTO proof.admission_clock VALUES (true,NULL);
CREATE FUNCTION proof.server_time() RETURNS timestamptz LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
DECLARE sampled timestamptz;
BEGIN
    SELECT coalesce(instant,clock_timestamp()) INTO STRICT sampled FROM proof.admission_clock WHERE singleton;
    RETURN sampled;
END $$;
REVOKE ALL ON FUNCTION proof.server_time() FROM PUBLIC;
CREATE TABLE proof.admission_head(tenant_id int PRIMARY KEY, next_epoch bigint NOT NULL
    CHECK(next_epoch BETWEEN 1 AND 1000000000));
INSERT INTO proof.admission_head VALUES(1,1),(2,1);
CREATE TABLE proof.admission_ticket(tenant_id int, epoch int CHECK(epoch BETWEEN 1 AND 999999999),
    actor text NOT NULL, workspace text NOT NULL, generation int NOT NULL, command_schema text NOT NULL,
    issued_ms bigint NOT NULL, expires_ms bigint NOT NULL, ticket bytea NOT NULL, trust jsonb NOT NULL,
    PRIMARY KEY(tenant_id,epoch), CHECK(issued_ms>=0 AND expires_ms=issued_ms+2592000000),
    CHECK(octet_length(ticket) BETWEEN 1 AND 4096));
CREATE FUNCTION proof.admission_valid(c jsonb, accepted timestamptz) RETURNS bool LANGUAGE sql
SET search_path = pg_catalog, pg_temp AS $$
    SELECT EXISTS(SELECT 1 FROM proof.admission_ticket t
        WHERE t.tenant_id=(c->>'tenant')::int AND t.epoch=(c->>'epoch')::int
        AND t.actor=c->>'actor' AND t.workspace=c->>'workspace'
        AND t.generation=(c->>'generation')::int AND t.command_schema=c->>'schema'
        AND extract(epoch FROM accepted)*1000>=t.issued_ms
        AND extract(epoch FROM accepted)*1000<t.expires_ms)
$$;
REVOKE ALL ON FUNCTION proof.admission_valid(jsonb,timestamptz) FROM PUBLIC;
"""


def admission_schema(source: str = COMMAND_SCHEMA) -> str:
    """Isolated variant; exact replacements fail closed when the legacy proof changes."""
    replacements = [
        ("clock_timestamp()", "proof.server_time()", 2),
        (
            "IF NOT authority.workspace_open OR authority.epoch IS DISTINCT FROM (c->>'epoch')::int",
            "IF NOT authority.workspace_open",
            1,
        ),
        ("accepted>=authority.admission_deadline", "NOT proof.admission_valid(c,accepted)", 1),
    ]
    for old, new, count in replacements:
        if source.count(old) != count:
            raise ValueError("Admission proof source changed")
        source = source.replace(old, new)
    return REGISTRY_SCHEMA + source


ADMISSION_SCHEMA = admission_schema()


def issue_registered(
    owner: Connection,
    actor: Connection,
    issuer: AdmissionIssuer,
    *,
    command_schema: str = "command-proof-v1",
) -> bytes:
    """Authenticated registry issue; owner is trusted server, never browser input."""
    _require(type(command_schema) is str and command_schema in COMMAND_SCHEMAS)
    role, tenant = _principal(owner, actor)
    trust = deepcopy(issuer.trust)
    with owner.transaction():
        authority = owner.execute(
            "SELECT actor,workspace,generation,allowed,workspace_open,session_expires "
            "FROM proof.command_authority WHERE tenant_id=%s FOR UPDATE",
            (tenant,),
        ).fetchone()
        _require(authority is not None)
        if authority is None:
            raise ValueError("Missing authority")
        _require(authority[0] == role and authority[3] is True and authority[4] is True)
        allocated = owner.execute(
            "UPDATE proof.admission_head SET next_epoch=next_epoch+1 "
            "WHERE tenant_id=%s AND next_epoch<=999999999 RETURNING next_epoch-1",
            (tenant,),
        ).fetchone()
        _require(allocated is not None)
        if allocated is None:
            raise ValueError("Missing or exhausted admission head")
        clock = owner.execute("SELECT proof.server_time()").fetchone()
        if clock is None or not isinstance(clock[0], datetime):
            raise ValueError("Missing server clock")
        instant = clock[
            0
        ]  # Sample after authority AND counter locks, retain microseconds for session.
        _require(instant < authority[5])
        delta = instant - datetime(1970, 1, 1, tzinfo=UTC)
        issued = delta.days * 86400000 + delta.seconds * 1000 + delta.microseconds // 1000
        epoch = int(allocated[0])
        context = {
            "tenant": tenant,
            "actor": role,
            "workspace": authority[1],
            "generation": authority[2],
        }
        ticket = issuer.issue(context, epoch, issued, command_schema=command_schema)
        payload = verify_admission(ticket, trust, context, issued, command_schema=command_schema)
        _require(
            payload["epoch"] == epoch
            and payload["issued_at"] == issued
            and payload["expires_at"] == issued + DURATION
        )
        owner.execute(
            "INSERT INTO proof.admission_ticket VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                tenant,
                epoch,
                role,
                authority[1],
                authority[2],
                command_schema,
                issued,
                issued + DURATION,
                ticket,
                Jsonb(trust),
            ),
        )
        owner.execute(
            "UPDATE proof.command_authority SET epoch=%s WHERE tenant_id=%s", (epoch, tenant)
        )
    return ticket


EXTENDED_SCHEMA = """
CREATE TABLE proof.extended_evidence(tenant_id int, operation uuid, accepted_at timestamptz NOT NULL,
    command_body bytea NOT NULL, base_reference jsonb NOT NULL, result_reference jsonb NOT NULL,
    attachment bytea NOT NULL, attachment_hash bytea NOT NULL, PRIMARY KEY(tenant_id,operation),
    FOREIGN KEY(tenant_id,operation) REFERENCES proof.command_receipt(tenant_id,operation),
    CHECK(octet_length(attachment) BETWEEN 1 AND 65536 AND sha256(attachment)=attachment_hash));
CREATE FUNCTION proof.entity_evidence_base(body bytea, generation int) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path=pg_catalog,pg_temp AS $$
DECLARE prefix text:='entity-json-utf8-v1'||chr(10); raw text:=convert_from(body,'UTF8'); c jsonb; base jsonb;
BEGIN
    IF left(raw,length(prefix)) IS DISTINCT FROM prefix THEN RETURN NULL; END IF;
    c:=substring(raw FROM length(prefix)+1)::jsonb;
    IF (jsonb_typeof(c)='object' AND c->>'schema'='entity-command-proof-v1'
        AND c->'generation'=to_jsonb(generation) AND c->>'kind' IN ('customer','order')
        AND jsonb_typeof(c->'client_uuid')='string') IS NOT TRUE THEN RETURN NULL; END IF;
    base:=jsonb_build_object('profile','entity-binding-base-v1','generation',generation,
        'kind',c->>'kind','client_uuid',c->>'client_uuid','client_state','unbound');
    IF c->>'kind'='order' THEN
        IF (jsonb_typeof(c->'customer_client')='string' AND jsonb_typeof(c->'predecessor')='string')
            IS NOT TRUE THEN RETURN NULL; END IF;
        base:=base||jsonb_build_object('customer_client',c->>'customer_client','predecessor',c->>'predecessor');
    END IF;
    RETURN base;
END $$;
REVOKE ALL ON FUNCTION proof.entity_evidence_base(bytea,int) FROM PUBLIC;
CREATE FUNCTION proof.require_extended() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
DECLARE evidence proof.extended_evidence%ROWTYPE; receipt jsonb:=convert_from(NEW.result,'UTF8')::jsonb; base jsonb;
BEGIN
    SELECT * INTO evidence FROM proof.extended_evidence WHERE tenant_id=NEW.tenant_id AND operation=NEW.operation;
    IF NOT FOUND OR evidence.accepted_at IS DISTINCT FROM NEW.accepted_at
        OR sha256(evidence.command_body) IS DISTINCT FROM NEW.request_hash
        OR evidence.result_reference IS DISTINCT FROM receipt->'result'
        THEN RAISE EXCEPTION 'Extended evidence required'; END IF;
    IF receipt->>'schema'='command-receipt-proof-v1' AND receipt->>'hash_profile'='command-json-ascii-v1' THEN
        base:=jsonb_build_object('object_id',NEW.object_id,'revision',NEW.revision-1,'generation',NEW.generation);
    ELSIF receipt->>'schema'='entity-mapping-receipt-proof-v1' AND receipt->>'hash_profile'='entity-json-utf8-v1' THEN
        base:=proof.entity_evidence_base(evidence.command_body,NEW.generation);
    ELSE RAISE EXCEPTION 'Extended evidence required'; END IF;
    IF base IS NULL OR evidence.base_reference IS DISTINCT FROM base THEN RAISE EXCEPTION 'Extended evidence required'; END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION proof.require_extended() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER complete_evidence AFTER INSERT ON proof.command_receipt
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION proof.require_extended();
"""


def _extended_data(owner: Connection, command: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    if command["schema"] == "command-proof-v1":
        query = "SELECT proof.command_bytes(%s)"
        base = {
            "object_id": command["object_id"],
            "revision": command["base_revision"],
            "generation": command["generation"],
        }
    elif command["schema"] == "entity-command-proof-v1":
        query = "SELECT proof.entity_bytes(%s)"
        base = {
            "profile": "entity-binding-base-v1",
            "generation": command["generation"],
            "kind": command["kind"],
            "client_uuid": command["client_uuid"],
            "client_state": "unbound",
        }
        if command["kind"] == "order":
            base.update(
                customer_client=command["customer_client"], predecessor=command["predecessor"]
            )
    else:
        raise ValueError("Unknown evidence command schema")
    row = owner.execute(query, (Jsonb(command),)).fetchone()
    if row is None or not isinstance(row[0], bytes):
        raise ValueError("Missing evidence command bytes")
    return row[0], base


def apply_extended(
    owner: Connection,
    actor: Connection,
    supplied: dict[str, Any],
    issuer: AckIssuer | None,
    attachment: bytes | None,
    hook: Callable[[str], None] = lambda _: None,
) -> dict[str, Any]:
    """Commit evidence only for new receipt; availability is a separate later observation."""
    command = deepcopy(supplied)
    _require(attachment is None or type(attachment) is bytes and 1 <= len(attachment) <= 65536)
    blob = bytes(attachment) if attachment is not None else None

    def capture(stage: str) -> None:
        if stage == "stored":
            if blob is None:
                raise ValueError("Recovery attachment required for a new receipt")
            row = owner.execute(
                "SELECT accepted_at,result FROM proof.command_receipt WHERE tenant_id=%s AND operation=%s",
                (command["tenant"], command["operation"]),
            ).fetchone()
            if row is None:
                raise ValueError("Missing committed-command candidate")
            result = json.loads(row[1])["result"]
            body, base = _extended_data(owner, command)
            owner.execute(
                "INSERT INTO proof.extended_evidence VALUES (%s,%s,%s,%s,%s,%s,%s,sha256(%s))",
                (
                    command["tenant"],
                    command["operation"],
                    row[0],
                    body,
                    Jsonb(base),
                    Jsonb(result),
                    blob,
                    blob,
                ),
            )
        hook(stage)

    ack = apply_signed(owner, actor, command, issuer, capture)
    available = owner.execute(
        "SELECT EXISTS(SELECT 1 FROM proof.extended_evidence WHERE tenant_id=%s AND operation=%s)",
        (command["tenant"], command["operation"]),
    ).fetchall()[0][0]
    return {"ack": ack, "extended_available": bool(available)}


def compact_extended(owner: Connection, actor: Connection) -> int:
    """Trusted fixture maintenance; never touches compact receipts, ACKs, audit or intents."""
    _, tenant = _principal(owner, actor)
    with owner.transaction():
        row = owner.execute("SELECT proof.server_time()").fetchone()
        if row is None:
            raise ValueError("Missing clock")
        count = owner.execute(
            "DELETE FROM proof.extended_evidence e USING proof.command_receipt r "
            "WHERE e.tenant_id=%s AND r.tenant_id=e.tenant_id AND r.operation=e.operation "
            "AND extract(epoch FROM (%s::timestamptz-r.accepted_at)) >= 15552000",
            (tenant, row[0]),
        ).rowcount
    return count
