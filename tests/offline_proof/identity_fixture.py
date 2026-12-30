"""Tenant-bound identity primitives; no transport receipt or admission claim."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus

IDENTITY_SCHEMA = """
CREATE TABLE proof.identity_customer(tenant_id int, id bigint GENERATED ALWAYS AS IDENTITY,
    stable_id uuid NOT NULL DEFAULT gen_random_uuid(), name text NOT NULL, email text NOT NULL,
    PRIMARY KEY(tenant_id,id), UNIQUE(tenant_id,stable_id));
CREATE UNIQUE INDEX identity_customer_mail ON proof.identity_customer(tenant_id,lower(email)) WHERE email<>'';
CREATE TABLE proof.identity_order(tenant_id int, id bigint GENERATED ALWAYS AS IDENTITY,
    stable_id uuid NOT NULL DEFAULT gen_random_uuid(), customer_uuid uuid NOT NULL,
    value int NOT NULL CHECK(value BETWEEN 0 AND 999999999),
    PRIMARY KEY(tenant_id,id), UNIQUE(tenant_id,stable_id),
    FOREIGN KEY(tenant_id,customer_uuid) REFERENCES proof.identity_customer(tenant_id,stable_id));
CREATE TABLE proof.identity_map(tenant_id int, client_uuid uuid, kind text NOT NULL CHECK(kind IN ('customer','order')),
    server_id bigint NOT NULL, server_uuid uuid NOT NULL, creation jsonb NOT NULL,
    PRIMARY KEY(tenant_id,client_uuid));
ALTER TABLE proof.identity_customer ENABLE ROW LEVEL SECURITY;
ALTER TABLE proof.identity_order ENABLE ROW LEVEL SECURITY;
ALTER TABLE proof.identity_map ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_customer ON proof.identity_customer USING(tenant_id=proof.tenant());
CREATE POLICY tenant_order ON proof.identity_order USING(tenant_id=proof.tenant());
CREATE POLICY tenant_mapping ON proof.identity_map USING(tenant_id=proof.tenant());
GRANT SELECT ON proof.identity_customer,proof.identity_order,proof.identity_map TO writer_a,writer_b;
CREATE FUNCTION proof.identity_action(client uuid, requested_kind text, data jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
DECLARE tenant int:=proof.tenant(); mapped proof.identity_map%ROWTYPE;
    target_id bigint; target_uuid uuid; normalized text; live bool;
BEGIN
    IF tenant IS NULL OR client IS NULL OR requested_kind IS NULL OR requested_kind NOT IN ('customer','order')
        THEN RAISE EXCEPTION 'Invalid identity context'; END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(tenant::text||':'||client::text,0));
    SELECT * INTO mapped FROM proof.identity_map WHERE tenant_id=tenant AND client_uuid=client;
    IF FOUND THEN
        IF mapped.kind IS DISTINCT FROM requested_kind OR mapped.creation IS DISTINCT FROM data
            THEN RAISE EXCEPTION 'Client identity already bound'; END IF;
        SELECT CASE WHEN requested_kind='customer' THEN EXISTS(SELECT 1 FROM proof.identity_customer
            WHERE tenant_id=tenant AND id=mapped.server_id AND stable_id=mapped.server_uuid FOR KEY SHARE)
            ELSE EXISTS(SELECT 1 FROM proof.identity_order
            WHERE tenant_id=tenant AND id=mapped.server_id AND stable_id=mapped.server_uuid FOR KEY SHARE) END INTO live;
        IF NOT live THEN RAISE EXCEPTION 'Mapped business object missing'; END IF;
        target_id:=mapped.server_id; target_uuid:=mapped.server_uuid;
    ELSE
        IF requested_kind='customer' THEN
            IF jsonb_typeof(data->'name') IS DISTINCT FROM 'string' OR length(data->>'name') NOT BETWEEN 1 AND 80
                OR jsonb_typeof(data->'email') IS DISTINCT FROM 'string' OR length(data->>'email')>254
                OR octet_length(data->>'email')<>length(data->>'email') THEN RAISE EXCEPTION 'Invalid customer input'; END IF;
            normalized:=btrim(data->>'email',E' \\t\\n\\r\\f'||chr(11)||chr(28)||chr(29)||chr(30)||chr(31));
            IF normalized<>'' AND normalized !~ '^[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+[.][A-Za-z]{2,}$'
                THEN RAISE EXCEPTION 'Invalid customer input'; END IF;
            INSERT INTO proof.identity_customer(tenant_id,name,email) VALUES(tenant,data->>'name',normalized)
                ON CONFLICT(tenant_id,lower(email)) WHERE email<>'' DO NOTHING RETURNING id,stable_id INTO target_id,target_uuid;
            IF NOT FOUND THEN
                -- A separate statement sees the now-committed unique-index winner.
                SELECT id,stable_id INTO STRICT target_id,target_uuid FROM proof.identity_customer
                    WHERE tenant_id=tenant AND lower(email)=lower(normalized) FOR KEY SHARE;
            END IF;
        ELSE
            IF jsonb_typeof(data->'value') IS DISTINCT FROM 'number' OR
                (data->>'value' ~ '^(0|[1-9][0-9]{0,8})$') IS NOT TRUE THEN RAISE EXCEPTION 'Invalid order input'; END IF;
            SELECT m.server_uuid INTO target_uuid FROM proof.identity_map m JOIN proof.identity_customer c
                ON c.tenant_id=m.tenant_id AND c.id=m.server_id AND c.stable_id=m.server_uuid
                WHERE m.tenant_id=tenant AND m.client_uuid=(data->>'customer_client')::uuid AND m.kind='customer';
            IF NOT FOUND THEN RAISE EXCEPTION 'Live customer mapping required'; END IF;
            INSERT INTO proof.identity_order(tenant_id,customer_uuid,value) VALUES(tenant,target_uuid,(data->>'value')::int)
                RETURNING id,stable_id INTO target_id,target_uuid;
        END IF;
        INSERT INTO proof.identity_map VALUES(tenant,client,requested_kind,target_id,target_uuid,data);
    END IF;
    RETURN jsonb_build_object('client_uuid',client,'kind',requested_kind,'server_id',target_id,'server_uuid',target_uuid);
END $$;
REVOKE ALL ON FUNCTION proof.identity_action(uuid,text,jsonb) FROM PUBLIC;
CREATE FUNCTION proof.create_identity_customer(client uuid, name text, email text) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT proof.identity_action(client,'customer',jsonb_build_object('name',name,'email',email))
$$;
CREATE FUNCTION proof.create_identity_order(client uuid, customer_client uuid, value int) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog,pg_temp AS $$
    SELECT proof.identity_action(client,'order',jsonb_build_object('customer_client',customer_client,'value',value))
$$;
REVOKE ALL ON FUNCTION proof.create_identity_customer(uuid,text,text),proof.create_identity_order(uuid,uuid,int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION proof.create_identity_customer(uuid,text,text),proof.create_identity_order(uuid,uuid,int) TO writer_a,writer_b;
"""

IDENTITY_SCHEMA += r"""
CREATE FUNCTION proof.entity_bytes(c jsonb) RETURNS bytea LANGUAGE plpgsql IMMUTABLE
SET search_path=pg_catalog,pg_temp AS $$
DECLARE fields text[]; mail text;
BEGIN
    IF jsonb_typeof(c) IS DISTINCT FROM 'object' OR jsonb_typeof(c->'kind') IS DISTINCT FROM 'string'
        OR c->>'kind' NOT IN ('customer','order') THEN RAISE EXCEPTION 'Invalid entity command'; END IF;
    fields:=ARRAY['schema','tenant','actor','workspace','generation','epoch','operation','kind','client_uuid']
        || CASE WHEN c->>'kind'='customer' THEN ARRAY['name','email'] ELSE ARRAY['customer_client','predecessor','value'] END;
    IF NOT(c ?& fields) OR (SELECT count(*) FROM jsonb_object_keys(c))<>cardinality(fields)
        THEN RAISE EXCEPTION 'Invalid entity shape'; END IF;
    IF EXISTS(SELECT 1 FROM jsonb_each(c) e WHERE jsonb_typeof(e.value) IS DISTINCT FROM
        CASE WHEN e.key IN ('tenant','generation','epoch','value') THEN 'number' ELSE 'string' END)
        THEN RAISE EXCEPTION 'Invalid entity type'; END IF;
    IF EXISTS(SELECT 1 FROM jsonb_each_text(c) e WHERE e.key IN ('tenant','generation','epoch','value')
        AND e.value !~ '^(0|[1-9][0-9]{0,8})$') THEN RAISE EXCEPTION 'Invalid entity integer'; END IF;
    IF (c->>'tenant')::int<1 OR (c->>'generation')::int<1 OR (c->>'epoch')::int<1
        OR c->>'schema'<>'entity-command-proof-v1' OR c->>'actor' NOT IN ('writer_a','writer_b')
        OR c->>'workspace' !~ '^[a-z0-9-]{1,80}$' THEN RAISE EXCEPTION 'Invalid entity context'; END IF;
    IF EXISTS(SELECT 1 FROM jsonb_each_text(c) e WHERE e.key IN ('operation','client_uuid','customer_client','predecessor')
        AND e.value !~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$')
        THEN RAISE EXCEPTION 'Invalid entity identity'; END IF;
    IF c->>'kind'='customer' THEN
        mail:=btrim(c->>'email',E' \t\n\r\f'||chr(11)||chr(28)||chr(29)||chr(30)||chr(31));
        IF length(c->>'name') NOT BETWEEN 1 AND 80 OR length(c->>'email')>254
            OR octet_length(c->>'email')<>length(c->>'email')
            OR (mail<>'' AND mail !~ '^[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+[.][A-Za-z]{2,}$')
            THEN RAISE EXCEPTION 'Invalid entity customer'; END IF;
    ELSIF c->>'predecessor'=c->>'operation' THEN RAISE EXCEPTION 'Invalid entity predecessor'; END IF;
    RETURN convert_to('entity-json-utf8-v1'||chr(10)||'{'||
        (SELECT string_agg(to_jsonb(e.key)::text||':'||e.value::text,',' ORDER BY e.key COLLATE "C") FROM jsonb_each(c) e)||'}','UTF8');
END $$;
REVOKE ALL ON FUNCTION proof.entity_bytes(jsonb) FROM PUBLIC;
"""


def _entity_require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid entity command")


def _entity_shape(supplied: Any) -> dict[str, Any]:
    _entity_require(type(supplied) is dict)
    c: dict[str, Any] = dict(supplied)
    _entity_require(type(c.get("kind")) is str and c["kind"] in ("customer", "order"))
    common = {
        "schema",
        "tenant",
        "actor",
        "workspace",
        "generation",
        "epoch",
        "operation",
        "kind",
        "client_uuid",
    }
    fields = (
        {"name", "email"}
        if c["kind"] == "customer"
        else {"customer_client", "predecessor", "value"}
    )
    _entity_require(set(c) == common | fields)
    integers = {"tenant", "generation", "epoch"} | ({"value"} if c["kind"] == "order" else set())
    _entity_require(
        all(
            type(c[key]) is int and (0 if key == "value" else 1) <= c[key] <= 999999999
            for key in integers
        )
    )
    _entity_require(
        all(
            type(value) is str and "\x00" not in value
            for key, value in c.items()
            if key not in integers
        )
    )
    return c


def _entity_values(c: dict[str, Any]) -> None:
    _entity_require(
        c["schema"] == "entity-command-proof-v1" and c["actor"] in ("writer_a", "writer_b")
    )
    _entity_require(re.fullmatch(r"[a-z0-9-]{1,80}", c["workspace"]) is not None)
    for key in {"operation", "client_uuid", "customer_client", "predecessor"} & set(c):
        _entity_require(
            re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", c[key]
            )
            is not None
        )
    if c["kind"] == "customer":
        _entity_require(
            1 <= len(c["name"]) <= 80 and len(c["email"]) <= 254 and c["email"].isascii()
        )
        mail = c["email"].strip()
        _entity_require(
            mail == ""
            or re.fullmatch(r"[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+[.][A-Za-z]{2,}", mail) is not None
        )
    else:
        _entity_require(c["predecessor"] != c["operation"])


def entity_bytes(supplied: Any) -> bytes:
    """Strict flat DTO canonicalization, not a raw JSON parser or authorization check."""
    c = _entity_shape(supplied)
    _entity_values(c)
    return b"entity-json-utf8-v1\n" + json.dumps(
        c, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf8", errors="strict")


Connection = psycopg.Connection[tuple[Any, ...]]


def _write(
    db: Connection, name: str, args: tuple[Any, ...], hook: Callable[[], None]
) -> dict[str, Any]:
    if (
        db.info.user not in ("writer_a", "writer_b")
        or not db.autocommit
        or db.info.transaction_status != TransactionStatus.IDLE
    ):
        raise ValueError("Independent writer connection required")
    if name not in ("create_identity_customer", "create_identity_order"):
        raise ValueError("Unknown primitive")
    with db.transaction():
        statement = sql.SQL("SELECT proof.{}({})").format(
            sql.Identifier(name), sql.SQL(",").join([sql.Placeholder()] * len(args))
        )
        row = db.execute(statement, args).fetchone()
        if row is None or not isinstance(row[0], dict):
            raise ValueError("Missing identity result")
        result: dict[str, Any] = row[0]
        hook()
    return result


def create_customer(
    db: Connection, client: str, name: str, email: str, hook: Callable[[], None] = lambda: None
) -> dict[str, Any]:
    return _write(db, "create_identity_customer", (client, name, email), hook)


def create_order(
    db: Connection,
    client: str,
    customer_client: str,
    value: int,
    hook: Callable[[], None] = lambda: None,
) -> dict[str, Any]:
    return _write(db, "create_identity_order", (client, customer_client, value), hook)
