"""Isolated PostgreSQL capture experiment; never imports application settings."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import psycopg

PYTHON = "python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159"
POSTGRES = "postgres:16@sha256:5db6dac2ef5dcff512f4f00a009c3c332b9f2f28f24277175bf3e4a3d02ef83a"
SCHEMA = """
DROP SCHEMA IF EXISTS proof CASCADE;
CREATE SCHEMA proof;
CREATE FUNCTION proof.tenant() RETURNS int LANGUAGE sql STABLE AS
$$ SELECT CASE session_user WHEN 'writer_a' THEN 1 WHEN 'writer_b' THEN 2 END $$;
CREATE TABLE proof.parent (id int PRIMARY KEY, tenant_id int NOT NULL,
    value int NOT NULL CHECK(value>=0), secret text);
CREATE TABLE proof.child (id int PRIMARY KEY, parent_id int NOT NULL
    REFERENCES proof.parent(id) ON DELETE CASCADE, value int NOT NULL CHECK(value>=0), secret text);
CREATE TABLE proof.ownership (kind text, object_id int, tenant_id int NOT NULL,
    PRIMARY KEY(kind,object_id));
CREATE TABLE proof.journal (event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    txid xid8 NOT NULL, tenant_id int NOT NULL, actor text NOT NULL, kind text NOT NULL,
    object_id int NOT NULL, operation text NOT NULL, payload jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT '2026-11-04T12:00:00Z');
CREATE FUNCTION proof.capture() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, pg_temp AS $$
DECLARE r record; tenant int; previous_tenant int; payload jsonb;
BEGIN
    IF TG_OP='DELETE' THEN r := OLD; ELSE r := NEW; END IF;
    IF TG_OP<>'INSERT' THEN
        SELECT tenant_id INTO STRICT previous_tenant FROM proof.ownership
            WHERE kind=TG_TABLE_NAME AND object_id=OLD.id;
        IF r.id<>OLD.id THEN RAISE EXCEPTION 'Immutable object ID'; END IF;
    END IF;
    payload := jsonb_build_object('value',r.value);
    IF TG_TABLE_NAME='parent' THEN
        tenant := r.tenant_id;
    ELSIF TG_TABLE_NAME='child' THEN
        IF TG_OP='DELETE' THEN tenant := previous_tenant;
        ELSE SELECT tenant_id INTO STRICT tenant FROM proof.parent WHERE id=r.parent_id; END IF;
        payload := payload || jsonb_build_object('parent',r.parent_id);
        IF TG_OP<>'INSERT' THEN
            payload := payload || jsonb_build_object('old_parent',OLD.parent_id);
        END IF;
    ELSE RAISE EXCEPTION 'Unregistered source'; END IF;
    IF tenant IS DISTINCT FROM proof.tenant() OR
       (TG_OP<>'INSERT' AND tenant IS DISTINCT FROM previous_tenant) THEN
        RAISE EXCEPTION 'Invalid tenant or actor';
    END IF;
    IF TG_OP='INSERT' THEN INSERT INTO proof.ownership VALUES (TG_TABLE_NAME,r.id,tenant);
    ELSIF TG_OP='DELETE' THEN
        DELETE FROM proof.ownership WHERE kind=TG_TABLE_NAME AND object_id=r.id;
    END IF;
    INSERT INTO proof.journal (txid,tenant_id,actor,kind,object_id,operation,payload)
        VALUES (pg_current_xact_id(),tenant,session_user,TG_TABLE_NAME,r.id,TG_OP,payload);
    RETURN NULL;
END $$;
CREATE TRIGGER capture AFTER INSERT OR UPDATE OR DELETE ON proof.parent
    FOR EACH ROW EXECUTE FUNCTION proof.capture();
CREATE TRIGGER capture AFTER INSERT OR UPDATE OR DELETE ON proof.child
    FOR EACH ROW EXECUTE FUNCTION proof.capture();
ALTER TABLE proof.parent ENABLE ROW LEVEL SECURITY;
ALTER TABLE proof.child ENABLE ROW LEVEL SECURITY;
ALTER TABLE proof.journal ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON proof.parent USING (tenant_id=proof.tenant());
CREATE POLICY scope ON proof.child USING
    (EXISTS (SELECT 1 FROM proof.parent p WHERE p.id=parent_id AND p.tenant_id=proof.tenant()));
CREATE POLICY scope ON proof.journal FOR SELECT USING (tenant_id=proof.tenant());
REVOKE ALL ON FUNCTION proof.capture() FROM PUBLIC;
GRANT USAGE ON SCHEMA proof TO writer_a,writer_b;
GRANT SELECT,INSERT,UPDATE,DELETE ON proof.parent,proof.child TO writer_a,writer_b;
GRANT SELECT ON proof.journal TO writer_a,writer_b;
"""


def connect(role: str) -> psycopg.Connection[tuple[Any, ...]]:
    import psycopg
    from psycopg import sql

    database = os.environ.get("OFFLINE_PROOF_DB", "")
    if (
        os.environ.get("OFFLINE_PROOF_REQUIRED") != "1"
        or not re.fullmatch(r"offline_proof_[0-9a-f]{12}", database)
        or role not in ("postgres", "writer_a", "writer_b")
        or any(os.environ.get(k) for k in ("DATABASE_URL", "DJANGO_SETTINGS_MODULE", "PGSERVICE"))
    ):
        raise RuntimeError("Isolated proof configuration required")
    password = os.environ["OFFLINE_PROOF_PASSWORD"]
    connection = psycopg.connect(
        host="/var/run/postgresql",
        dbname=database,
        user=role,
        password=password,
        autocommit=True,
        connect_timeout=5,
        options="-c statement_timeout=5000 -c lock_timeout=2000",
    )
    if connection.info.server_version // 10000 != 16 or connection.info.dbname != database:
        connection.close()
        raise RuntimeError("Expected isolated PostgreSQL 16 database")
    if role == "postgres":
        logging.info("PostgreSQL %s database %s", connection.info.server_version, database)
        for writer in ("writer_a", "writer_b"):
            if not connection.execute(
                "SELECT 1 FROM pg_roles WHERE rolname=%s", (writer,)
            ).fetchone():
                connection.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(writer), sql.Literal(password)
                    )
                )
    return connection


def _prepare(
    context: Path,
    restore_control: bool = False,
    restore_database: bool = False,
    bulk_work: bool = False,
    restore_crash: bool = False,
) -> None:
    root = Path(__file__).resolve().parents[2]
    target = context / "tests" / "offline_proof"
    target.mkdir(parents=True)
    (target.parent / "__init__.py").touch()
    names: tuple[str, ...] = (
        "__init__.py",
        "journal_fixture.py",
        "test_journal.py",
        "publication_fixture.py",
        "test_publication.py",
        "replica_fixture.py",
        "test_replica.py",
        "command_fixture.py",
        "test_command_receipts.py",
        "signed_receipt_fixture.py",
        "admission_fixture.py",
        "identity_fixture.py",
        "test_identity.py",
        "entity_acceptance_fixture.py",
        "test_entity_receipts.py",
        "test_entity_concurrency.py",
        "test_entity_evidence.py",
        "test_signed_receipts.py",
    )
    if restore_control:
        names += ("restore_control.py", "test_restore_control.py", "test_restore_acceptance.py")
    if restore_database:
        names += (
            "restore_control.py",
            "restore_database_fixture.py",
            "test_restore_database.py",
            "restore_provider.py",
        )
    if bulk_work:
        names += ("test_bulk_work.py",)
    if restore_crash:
        names += (
            "restore_control.py",
            "restore_database_fixture.py",
            "restore_provider.py",
            "test_restore_database.py",
            "test_restore_crash.py",
        )
    for name in names:
        shutil.copyfile(Path(__file__).parent / name, target / name)
    shutil.copyfile(root / "requirements.lock", context / "requirements.lock")
    for source in sorted(context.rglob("*")):
        if source.is_file():
            logging.info(
                "%s %s",
                source.relative_to(context),
                hashlib.sha256(source.read_bytes()).hexdigest(),
            )
    restore_command = (
        'CMD ["python", "-m", "unittest", "tests.offline_proof.test_restore_control", "tests.offline_proof.test_restore_acceptance", "-v"]\n'
        if restore_control
        else ""
    )
    (context / "Dockerfile").write_text(
        f"FROM {PYTHON}\nWORKDIR /proof\n"
        "COPY requirements.lock .\nRUN pip install --no-cache-dir -r requirements.lock\n"
        'COPY tests tests\nCMD ["python", "-m", "unittest", "tests.offline_proof.test_journal", "tests.offline_proof.test_publication", "tests.offline_proof.test_replica", "tests.offline_proof.test_command_receipts", "tests.offline_proof.test_signed_receipts", "tests.offline_proof.test_identity", "tests.offline_proof.test_entity_receipts", "tests.offline_proof.test_entity_concurrency", "tests.offline_proof.test_entity_evidence", "-v"]\n'
        + restore_command
        + (
            'CMD ["python", "-m", "unittest", "tests.offline_proof.test_bulk_work", "-v"]\n'
            if bulk_work
            else ""
        )
    )


def _configuration(
    context: Path,
    database: str,
    password: str,
    restore_control: bool = False,
    bulk_work: bool = False,
) -> dict[str, Any]:
    configuration: dict[str, Any] = {
        "services": {
            "db": {
                "image": POSTGRES,
                "network_mode": "none",
                "command": ["postgres", "-c", "listen_addresses="],
                "environment": {
                    "POSTGRES_DB": database,
                    "POSTGRES_PASSWORD": password,
                    "POSTGRES_INITDB_ARGS": "--auth-local=scram-sha-256",
                    "PGPASSWORD": password,
                },
                "volumes": ["data:/var/lib/postgresql/data", "socket:/var/run/postgresql"],
                "healthcheck": {
                    "test": ["CMD", "pg_isready", "-U", "postgres"],
                    "interval": "1s",
                    "timeout": "5s",
                    "retries": 60,
                },
            },
            "proof": {
                "build": str(context),
                "network_mode": "none",
                "environment": {
                    "OFFLINE_PROOF_REQUIRED": "1",
                    "OFFLINE_PROOF_DB": database,
                    "OFFLINE_PROOF_PASSWORD": password,
                },
                "volumes": ["socket:/var/run/postgresql"],
                "depends_on": {"db": {"condition": "service_healthy"}},
            },
        },
        "volumes": {"data": {}, "socket": {}},
    }

    if restore_control:
        configuration["volumes"]["control"] = {}
        proof = configuration["services"]["proof"]
        proof["volumes"].append("control:/proof-control")
        proof["environment"]["OFFLINE_PROOF_CONTROL"] = "/proof-control"
    if bulk_work:
        configuration["volumes"]["export"] = {}
        proof = configuration["services"]["proof"]
        proof["volumes"].append("export:/proof-export")
        proof["environment"]["OFFLINE_PROOF_EXPORT"] = "/proof-export"
    return configuration


def _copy_export(command: list[str], context: Path, target: Path) -> None:
    """Copy the stopped proof container's framed export once; never overwrite a host file."""
    staged = context / "bulk-work.bin"
    subprocess.run(  # noqa: S603 - fixed local Docker argv, no shell
        command + ["cp", "proof:/proof-export/bulk-work.bin", str(staged)], check=True, timeout=120
    )
    with staged.open("rb") as source, target.open("xb") as output:
        shutil.copyfileobj(source, output)
        output.flush()
        os.fsync(output.fileno())


def _local_docker() -> list[str]:
    docker = shutil.which("docker")
    if docker is None:
        raise RuntimeError("Docker required")
    if any(os.environ.get(k) for k in ("DOCKER_HOST", "DOCKER_CONTEXT", "BUILDX_BUILDER")):
        raise RuntimeError("Remove Docker destination/builder overrides")

    endpoint = subprocess.check_output(  # noqa: S603 - local executable, fixed argv
        [docker, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
        text=True,
        timeout=15,
    ).strip()
    if not endpoint.startswith("unix://") or not Path(endpoint[7:]).is_socket():
        raise RuntimeError("Local Docker Unix socket required")
    return [docker, "--host", endpoint]


def run(
    restore_control: bool = False,
    restore_database: bool = False,
    bulk_work: bool = False,
    bulk_export: Path | None = None,
    restore_crash: bool = False,
) -> None:
    """Build locked dependencies online; run synthetic tests on an isolated local socket."""
    if sum((restore_control, restore_database, bulk_work, restore_crash)) > 1:
        raise ValueError("Proof modes are mutually exclusive")
    if bulk_export is not None and (
        not bulk_work
        or not bulk_export.is_absolute()
        or bulk_export.exists()
        or not bulk_export.parent.is_dir()
    ):
        raise ValueError("Bulk export needs bulk mode and a new absolute file in an existing dir")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    docker = _local_docker()
    run_id = secrets.token_hex(6)
    project = "offline-proof-" + run_id
    for resource in ("container", "volume"):
        probe = docker + [
            resource,
            "ls",
            "-aq" if resource == "container" else "-q",
            "--filter",
            "label=com.docker.compose.project=" + project,
        ]
        if subprocess.check_output(probe, text=True, timeout=15).strip():  # noqa: S603
            raise RuntimeError("Existing proof resources; refusing reuse or cleanup")
    with tempfile.TemporaryDirectory(prefix="offline-proof-") as directory:
        context = Path(directory)
        _prepare(context, restore_control, restore_database, bulk_work, restore_crash)
        configuration = _configuration(
            context,
            "offline_proof_" + run_id,
            secrets.token_urlsafe(32),
            restore_control or restore_database or restore_crash,
            bulk_work,
        )
        compose = context / "compose.json"
        compose.write_text(json.dumps(configuration))
        command = docker + ["compose", "--env-file", "/dev/null", "-p", project, "-f", str(compose)]
        try:
            subprocess.run(  # noqa: S603 - fixed local Docker argv, no shell
                command + ["build", "--builder", "default"], check=True, timeout=1200
            )
            if restore_database:
                from tests.offline_proof.restore_database_fixture import run_restore

                subprocess.run(  # noqa: S603 - fixed own local database service
                    command + ["up", "-d", "--wait", "db"], check=True, timeout=90
                )
                run_restore(command, context, "offline_proof_" + run_id)
            elif restore_crash:
                from tests.offline_proof.restore_crash_fixture import CrashArchive
                from tests.offline_proof.restore_database_fixture import run_restore

                subprocess.run(  # noqa: S603 - fixed own local database service
                    command + ["up", "-d", "--wait", "db"], check=True, timeout=90
                )
                module = "tests.offline_proof.test_restore_crash"
                run_restore(command, context, "offline_proof_" + run_id, module, CrashArchive)
            else:
                subprocess.run(  # noqa: S603 - fixed argv, local Docker; never a shell
                    command + ["up", "--abort-on-container-exit", "--exit-code-from", "proof"],
                    check=True,
                    timeout=900 if bulk_work else 180,
                )
                if bulk_export is not None:
                    _copy_export(command, context, bulk_export)
        finally:
            subprocess.run(  # noqa: S603 - fixed local Docker argv, no shell
                command + ["down", "--volumes", "--rmi", "local"], check=True, timeout=60
            )


if __name__ == "__main__":
    arguments = sys.argv[1:]
    export = len(arguments) == 3 and arguments[:2] == ["--bulk-work", "--export"]
    fixed: tuple[list[str], ...] = (
        [],
        ["--restore-control"],
        ["--restore-database"],
        ["--restore-crash"],
        ["--bulk-work"],
    )
    if arguments not in fixed and (not export):
        raise SystemExit(
            "Only fixed restore-control, restore-database, restore-crash or bulk-work modes"
        )
    run(
        restore_control=arguments == ["--restore-control"],
        restore_database=arguments == ["--restore-database"],
        bulk_work=arguments[:1] == ["--bulk-work"],
        bulk_export=Path(arguments[2]) if export else None,
        restore_crash=arguments == ["--restore-crash"],
    )
