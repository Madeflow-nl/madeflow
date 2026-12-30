"""One bounded server command; no Django auth, signed ACK or external execution."""

from __future__ import annotations

from typing import Any

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

COMMAND_SCHEMA = """
ALTER TABLE proof.parent ADD COLUMN revision int NOT NULL DEFAULT 0 CHECK(revision>=0);
CREATE TABLE proof.command_authority (tenant_id int PRIMARY KEY, actor text NOT NULL,
    workspace text NOT NULL, generation int NOT NULL, epoch int NOT NULL,
    allowed boolean NOT NULL, workspace_open boolean NOT NULL,
    session_expires timestamptz NOT NULL, admission_deadline timestamptz NOT NULL);
INSERT INTO proof.command_authority VALUES
    (1,'writer_a','workspace-a',1,1,true,true,'2100-01-01','2100-01-01'),
    (2,'writer_b','workspace-b',1,1,true,true,'2100-01-01','2100-01-01');
CREATE TABLE proof.command_receipt (tenant_id int, operation uuid, request_hash bytea NOT NULL,
    actor text NOT NULL, workspace text NOT NULL, epoch int NOT NULL, generation int NOT NULL,
    object_id int NOT NULL, revision int NOT NULL, result bytea NOT NULL,
    accepted_at timestamptz NOT NULL, PRIMARY KEY(tenant_id,operation));
CREATE TABLE proof.command_audit (tenant_id int, operation uuid, actor text NOT NULL,
    object_id int NOT NULL, revision int NOT NULL, PRIMARY KEY(tenant_id,operation));
CREATE TABLE proof.command_intent (tenant_id int, operation uuid, payload jsonb NOT NULL,
    state text NOT NULL CHECK(state='blocked'), PRIMARY KEY(tenant_id,operation));
CREATE FUNCTION proof.command_bytes(c jsonb) RETURNS bytea LANGUAGE sql IMMUTABLE
SET search_path = pg_catalog, pg_temp AS $$
    SELECT convert_to('command-json-ascii-v1'||chr(10)||'{'||
        string_agg(to_jsonb(e.key)::text||':'||e.value::text,',' ORDER BY e.key COLLATE "C")||'}','UTF8')
    FROM jsonb_each(c) e
$$;
REVOKE ALL ON FUNCTION proof.command_bytes(jsonb) FROM PUBLIC;
CREATE FUNCTION proof.apply_command(c jsonb) RETURNS bytea LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
DECLARE v_tenant int := proof.tenant(); v_op uuid; h bytea; response bytea; accepted timestamptz;
    authority proof.command_authority%ROWTYPE; saved proof.command_receipt%ROWTYPE;
    target proof.parent%ROWTYPE;
BEGIN
    IF jsonb_typeof(c) IS DISTINCT FROM 'object' THEN RAISE EXCEPTION 'Invalid command'; END IF;
    IF NOT (c ?& ARRAY['schema','tenant','actor','workspace','generation','epoch','operation',
        'object_id','base_revision','value','effect']) OR
        (SELECT count(*) FROM jsonb_object_keys(c))<>11 THEN RAISE EXCEPTION 'Invalid shape'; END IF;
    IF EXISTS (SELECT 1 FROM jsonb_each(c) e WHERE jsonb_typeof(e.value) IS DISTINCT FROM
        CASE WHEN e.key IN ('tenant','generation','epoch','object_id','base_revision','value') THEN 'number'
        WHEN e.key='effect' THEN 'boolean' ELSE 'string' END) THEN RAISE EXCEPTION 'Invalid type'; END IF;
    IF EXISTS (SELECT 1 FROM jsonb_each_text(c) e WHERE
        e.key IN ('tenant','generation','epoch','object_id','base_revision','value')
        AND e.value !~ '^(0|[1-9][0-9]{0,8})$') THEN RAISE EXCEPTION 'Invalid integer'; END IF;
    IF c->>'schema'<>'command-proof-v1' OR c->>'workspace' !~ '^[a-z0-9-]{1,80}$' OR
        c->>'operation' !~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$' OR
        (c->>'tenant')::int<1 OR (c->>'generation')::int<1 OR (c->>'epoch')::int<1 OR
        (c->>'object_id')::int<1 THEN RAISE EXCEPTION 'Invalid identity'; END IF;
    IF (c->>'tenant')::int IS DISTINCT FROM v_tenant OR
        c->>'actor' IS DISTINCT FROM session_user THEN RAISE EXCEPTION 'Invalid scope'; END IF;
    v_op := (c->>'operation')::uuid;
    SELECT * INTO STRICT authority FROM proof.command_authority WHERE tenant_id=v_tenant FOR UPDATE;
    IF authority.actor IS DISTINCT FROM session_user OR authority.workspace IS DISTINCT FROM c->>'workspace'
        OR authority.generation IS DISTINCT FROM (c->>'generation')::int OR NOT authority.allowed
        OR clock_timestamp()>=authority.session_expires THEN RAISE EXCEPTION 'Current authority rejected'; END IF;
    h := sha256(proof.command_bytes(c)); -- Validated ASCII strings, bounded integers and booleans only.
    SELECT * INTO saved FROM proof.command_receipt WHERE tenant_id=v_tenant AND operation=v_op;
    IF FOUND THEN
        IF saved.request_hash IS DISTINCT FROM h OR saved.actor IS DISTINCT FROM session_user OR
            saved.workspace IS DISTINCT FROM c->>'workspace' OR saved.epoch IS DISTINCT FROM (c->>'epoch')::int OR
            saved.generation IS DISTINCT FROM (c->>'generation')::int THEN RAISE EXCEPTION 'Changed retry'; END IF;
        RETURN saved.result; -- No business-row, active-epoch or admission lookup for an existing receipt.
    END IF;
    IF NOT authority.workspace_open OR authority.epoch IS DISTINCT FROM (c->>'epoch')::int
        THEN RAISE EXCEPTION 'Admission rejected'; END IF;
    SELECT * INTO STRICT target FROM proof.parent WHERE tenant_id=v_tenant AND id=(c->>'object_id')::int FOR UPDATE;
    accepted := clock_timestamp(); -- Time must be sampled after the last potentially blocking lock.
    IF accepted>=authority.session_expires OR accepted>=authority.admission_deadline OR
        target.revision IS DISTINCT FROM (c->>'base_revision')::int THEN RAISE EXCEPTION 'Expired or stale command'; END IF;
    UPDATE proof.parent SET value=(c->>'value')::int,revision=revision+1 WHERE tenant_id=v_tenant AND id=target.id
        RETURNING * INTO STRICT target;
    INSERT INTO proof.command_audit VALUES (v_tenant,v_op,session_user,target.id,target.revision);
    IF (c->>'effect')::boolean THEN
        INSERT INTO proof.command_intent VALUES (v_tenant,v_op,jsonb_build_object('object_id',target.id,
            'revision',target.revision,'kind','proof-effect'),'blocked');
    END IF;
    response := convert_to(jsonb_build_object('schema','command-receipt-proof-v1','tenant',v_tenant,
        'actor',session_user,'workspace',authority.workspace,'generation',authority.generation,
        'epoch',(c->>'epoch')::int,'operation',v_op,'hash_profile','command-json-ascii-v1',
        'request_hash',encode(h,'hex'),'code','accepted',
        'result',jsonb_build_object('object_id',target.id,'revision',target.revision,'value',target.value))::text,'UTF8');
    INSERT INTO proof.command_receipt VALUES (v_tenant,v_op,h,session_user,authority.workspace,
        (c->>'epoch')::int,authority.generation,target.id,target.revision,response,accepted);
    RETURN response;
END $$;
REVOKE ALL ON FUNCTION proof.apply_command(jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION proof.apply_command(jsonb) TO writer_a,writer_b;
"""


def apply_command(db: psycopg.Connection[tuple[Any, ...]], command: dict[str, Any]) -> bytes:
    """Return stored bytes only after this independent transaction has committed."""
    if (
        db.info.user not in ("writer_a", "writer_b")
        or db.info.transaction_status != TransactionStatus.IDLE
    ):
        raise ValueError("Independent authorized connection required")
    with db.transaction():
        row = db.execute("SELECT proof.apply_command(%s)", (Jsonb(command),)).fetchone()
        if row is None or not isinstance(row[0], bytes):
            raise RuntimeError("Missing command receipt")
        result = row[0]
    return result
