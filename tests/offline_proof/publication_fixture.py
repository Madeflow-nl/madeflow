"""Small full-projection protocol proof; no production auth, browser storage or scale claim."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

PUBLICATION_SCHEMA = """
CREATE TABLE proof.publication_head (tenant_id int PRIMARY KEY, revision int NOT NULL DEFAULT 0);
INSERT INTO proof.publication_head(tenant_id) VALUES (1),(2);
CREATE TABLE proof.publication (tenant_id int, revision int, body jsonb NOT NULL,
    PRIMARY KEY(tenant_id,revision));
INSERT INTO proof.publication VALUES (1,0,'{}'),(2,0,'{}');
CREATE TABLE proof.published_tx (tenant_id int, txid xid8, PRIMARY KEY(tenant_id,txid));
ALTER TABLE proof.publication ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON proof.publication FOR SELECT USING (tenant_id=proof.tenant());
GRANT SELECT ON proof.publication TO writer_a,writer_b;
"""
Connection = psycopg.Connection[tuple[Any, ...]]


def publish(db: Connection, tenant: int, hook: Callable[[str], None] = lambda _: None) -> int:
    """Internal projector: retry the entire RR transaction; never resume a stale cut."""
    if db.info.user != "postgres" or tenant not in (1, 2):
        raise ValueError("Internal publisher and known tenant required")
    for _ in range(3):
        try:
            return _publish(db, tenant, hook)
        except psycopg.errors.SerializationFailure:
            continue
    raise RuntimeError("Publisher contention; retry later")


def _publish(db: Connection, tenant: int, hook: Callable[[str], None]) -> int:
    with db.transaction():
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        db.execute("SELECT revision FROM proof.publication_head WHERE tenant_id=%s", (tenant,))
        hook("cut")
        revision = db.execute(
            "SELECT revision FROM proof.publication_head WHERE tenant_id=%s FOR UPDATE", (tenant,)
        ).fetchall()[0][0]
        pending = db.execute(
            "SELECT DISTINCT j.txid FROM proof.journal j WHERE tenant_id=%s AND NOT EXISTS (SELECT 1 FROM proof.published_tx p WHERE p.tenant_id=j.tenant_id AND p.txid=j.txid)",
            (tenant,),
        ).fetchall()
        if not pending:
            return int(revision)
        body = {
            f"{kind}:{pk}": None
            for kind, pk in db.execute(
                "SELECT DISTINCT kind,object_id FROM proof.journal WHERE tenant_id=%s", (tenant,)
            ).fetchall()
        }
        rows = db.execute(
            "SELECT 'parent',id,jsonb_build_object('value',value) FROM proof.parent WHERE tenant_id=%s UNION ALL SELECT 'child',c.id,jsonb_build_object('value',c.value,'parent',c.parent_id) FROM proof.child c JOIN proof.parent p ON p.id=c.parent_id WHERE p.tenant_id=%s",
            (tenant, tenant),
        ).fetchall()
        body.update({f"{kind}:{pk}": payload for kind, pk, payload in rows})
        revision += 1
        db.execute(
            "INSERT INTO proof.publication VALUES (%s,%s,%s)", (tenant, revision, Jsonb(body))
        )
        hook("group")
        db.execute(
            "INSERT INTO proof.published_tx SELECT DISTINCT tenant_id,txid FROM proof.journal WHERE tenant_id=%s ON CONFLICT DO NOTHING",
            (tenant,),
        )
        db.execute(
            "UPDATE proof.publication_head SET revision=%s WHERE tenant_id=%s", (revision, tenant)
        )
        hook("receipt")
    return int(revision)


def digest(records: list[Any]) -> str:
    return hashlib.sha256(
        json.dumps(records, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def chunks(db: Connection, after: int = 0, snapshot: bool = False) -> list[dict[str, Any]]:
    """One immutable publication read through tenant RLS; scope derives from the SQL login."""
    if type(after) is not int or after < 0 or db.info.user not in ("writer_a", "writer_b"):
        raise ValueError("Invalid reader or cursor")
    rows = db.execute(
        "SELECT tenant_id,revision,body FROM proof.publication WHERE tenant_id=proof.tenant() AND revision>%s ORDER BY CASE WHEN %s THEN -revision ELSE revision END LIMIT 1",
        (-1 if snapshot else after, snapshot),
    ).fetchall()
    if not rows:
        return []
    tenant, revision, body = rows[0]
    records = [[key, value] for key, value in sorted(body.items())]
    return [
        {
            "scope": [tenant, db.info.user],
            "revision": revision,
            "reset": snapshot,
            "index": index,
            "total": max(1, len(records)),
            "digest": digest(records),
            "end": index == max(1, len(records)) - 1,
            "records": records[index : index + 1],
        }
        for index in range(max(1, len(records)))
    ]
