"""Aparte databaserol voor de app (ADR-0019 Regel 7).

De rechten-tests draaien alleen op PostgreSQL (``make docker-test-pg``); op SQLite worden ze
overgeslagen. Rollen zijn cluster-breed, dus elke test maakt een eigen rol en ruimt hem op.
"""

from __future__ import annotations

import uuid
from io import StringIO
from unittest import skipUnless
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError, connection, transaction
from django.test import SimpleTestCase, TransactionTestCase

from core.services.db_rol import (
    DbRolFout,
    app_rol_inrichten,
    backup_rol_inrichten,
    huidige_rol,
)

TABEL = "test_db_rol_logboek"


@skipUnless(connection.vendor == "postgresql", "Rollen en rechten vereisen PostgreSQL")
class AppRolRechtenTests(TransactionTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.rol = f"test_app_{uuid.uuid4().hex[:10]}"
        with connection.cursor() as cursor:
            cursor.execute(f"CREATE TABLE {TABEL} (id serial PRIMARY KEY, tekst text)")
            cursor.execute(
                "CREATE FUNCTION test_db_rol_weiger() RETURNS trigger LANGUAGE plpgsql AS "
                "$$ BEGIN RAISE EXCEPTION 'alleen toevoegen'; END $$"
            )
            cursor.execute(
                f"CREATE TRIGGER test_db_rol_trigger BEFORE UPDATE OR DELETE ON {TABEL} "
                "FOR EACH ROW EXECUTE FUNCTION test_db_rol_weiger()"
            )

    def tearDown(self) -> None:
        with connection.cursor() as cursor:
            cursor.execute("RESET ROLE")
            cursor.execute(f"DROP TABLE IF EXISTS {TABEL}, test_db_rol_nieuw")
            cursor.execute("DROP FUNCTION IF EXISTS test_db_rol_weiger()")
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [self.rol])
            if cursor.fetchone():
                cursor.execute(f'DROP OWNED BY "{self.rol}"')
                cursor.execute(f'DROP ROLE "{self.rol}"')
        super().tearDown()

    def _inrichten(self) -> list[str]:
        with transaction.atomic(), connection.cursor() as cursor:
            return app_rol_inrichten(cursor, self.rol, "geheim-test", alleen_toevoegen=(TABEL,))

    def _als_app(self, opdracht: str) -> None:
        """Voer ``opdracht`` uit als de app-rol; een fout rolt alleen dit stuk terug."""
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'SET LOCAL ROLE "{self.rol}"')
            cursor.execute(opdracht)

    def test_rol_is_geen_superuser_en_mag_geen_rollen_of_databases(self) -> None:
        self._inrichten()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT rolsuper, rolcreaterole, rolcreatedb, rolcanlogin FROM pg_roles"
                " WHERE rolname = %s",
                [self.rol],
            )
            self.assertEqual(cursor.fetchone(), (False, False, False, True))

    def test_inrichten_is_idempotent(self) -> None:
        self.assertEqual(self._inrichten(), [TABEL])
        self.assertEqual(self._inrichten(), [TABEL])

    def test_app_rol_leest_en_schrijft_gewone_tabellen(self) -> None:
        self._inrichten()
        self._als_app("SELECT count(*) FROM core_tenant")
        self._als_app("INSERT INTO test_db_rol_logboek (tekst) VALUES ('regel')")

    def test_nieuwe_tabel_van_eigenaar_krijgt_rechten_via_default_privileges(self) -> None:
        self._inrichten()
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE test_db_rol_nieuw (id int)")
        self._als_app("INSERT INTO test_db_rol_nieuw VALUES (1)")
        self._als_app("SELECT * FROM test_db_rol_nieuw")

    def test_app_rol_kan_alleen_toevoegen_tabel_niet_wijzigen_of_legen(self) -> None:
        self._inrichten()
        self._als_app("INSERT INTO test_db_rol_logboek (tekst) VALUES ('regel')")
        for opdracht in (
            "UPDATE test_db_rol_logboek SET tekst = 'anders'",
            "DELETE FROM test_db_rol_logboek",
            f"TRUNCATE {TABEL}",
        ):
            with self.subTest(opdracht=opdracht), self.assertRaises(DatabaseError):
                self._als_app(opdracht)

    def test_app_rol_kan_trigger_tabel_of_rol_niet_aanpassen(self) -> None:
        self._inrichten()
        for opdracht in (
            f"DROP TRIGGER test_db_rol_trigger ON {TABEL}",
            f"ALTER TABLE {TABEL} DISABLE TRIGGER ALL",
            "ALTER TABLE core_tenant ADD COLUMN x int",
            "CREATE ROLE test_db_rol_indringer",
            "CREATE TABLE test_db_rol_eigen (id int)",
        ):
            with self.subTest(opdracht=opdracht), self.assertRaises(DatabaseError):
                self._als_app(opdracht)

    def test_weigert_eigenaarsrol_als_app_rol(self) -> None:
        with connection.cursor() as cursor:
            eigenaar = huidige_rol(cursor).rol
            with self.assertRaises(DbRolFout):
                app_rol_inrichten(cursor, eigenaar, None)

    def test_controleer_streng_faalt_als_superuser(self) -> None:
        with connection.cursor() as cursor:
            superuser = huidige_rol(cursor).superuser
        if not superuser:
            self.skipTest("Testdatabase draait niet als superuser.")
        with self.assertRaises(CommandError):
            call_command("db_rol_controleer", "--streng", stdout=StringIO())
        fout = StringIO()
        call_command("db_rol_controleer", stdout=StringIO(), stderr=fout)
        self.assertIn("WAARSCHUWING", fout.getvalue())

    def test_command_inrichten_leest_rol_uit_env(self) -> None:
        url = f"postgres://{self.rol}:geheim-test@db:5432/x"
        uit = StringIO()
        with patch.dict("os.environ", {"DATABASE_URL_APP": url}):
            call_command("db_rol_inrichten", stdout=uit)
        self.assertIn(self.rol, uit.getvalue())
        self.assertNotIn("geheim-test", uit.getvalue())


@skipUnless(connection.vendor == "postgresql", "Rollen en rechten vereisen PostgreSQL")
class BackupRolTests(TransactionTestCase):
    """De backup leest alles en kan niets wijzigen; geen eigenaarswachtwoord meer nodig."""

    def setUp(self) -> None:
        super().setUp()
        self.rol = f"test_backup_{uuid.uuid4().hex[:10]}"
        with connection.cursor() as cursor:
            cursor.execute(f"CREATE TABLE {TABEL} (id serial PRIMARY KEY, tekst text)")
            cursor.execute("INSERT INTO test_db_rol_logboek (tekst) VALUES ('bestaand')")

    def tearDown(self) -> None:
        with connection.cursor() as cursor:
            cursor.execute("RESET ROLE")
            cursor.execute(f"DROP TABLE IF EXISTS {TABEL}, test_db_rol_nieuw")
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [self.rol])
            if cursor.fetchone():
                cursor.execute(f'DROP OWNED BY "{self.rol}"')
                cursor.execute(f'DROP ROLE "{self.rol}"')
        super().tearDown()

    def _inrichten(self) -> None:
        with transaction.atomic(), connection.cursor() as cursor:
            backup_rol_inrichten(cursor, self.rol, "geheim-backup")

    def _als_backup(self, opdracht: str) -> list[tuple[object, ...]]:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'SET LOCAL ROLE "{self.rol}"')
            cursor.execute(opdracht)
            return cursor.fetchall() if cursor.description else []

    def test_leest_bestaande_en_nieuwe_tabellen(self) -> None:
        self._inrichten()
        self.assertEqual(self._als_backup("SELECT tekst FROM test_db_rol_logboek"), [("bestaand",)])
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE test_db_rol_nieuw (id int)")
            cursor.execute("INSERT INTO test_db_rol_nieuw VALUES (7)")
        self.assertEqual(self._als_backup("SELECT id FROM test_db_rol_nieuw"), [(7,)])

    def test_kan_niets_wijzigen_of_aanmaken(self) -> None:
        self._inrichten()
        for opdracht in (
            "INSERT INTO test_db_rol_logboek (tekst) VALUES ('x')",
            "UPDATE test_db_rol_logboek SET tekst = 'x'",
            "DELETE FROM test_db_rol_logboek",
            "TRUNCATE test_db_rol_logboek",
            "CREATE TABLE test_db_rol_kwaad (id int)",
            f'CREATE ROLE "{self.rol}_x"',
        ):
            with self.subTest(opdracht=opdracht), self.assertRaises(DatabaseError):
                self._als_backup(opdracht)

    def test_rol_is_geen_superuser_en_idempotent(self) -> None:
        self._inrichten()
        self._inrichten()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT rolsuper, rolcreaterole, rolcreatedb, rolcanlogin FROM pg_roles"
                " WHERE rolname = %s",
                [self.rol],
            )
            self.assertEqual(cursor.fetchone(), (False, False, False, True))

    def test_weigert_eigenaarsrol(self) -> None:
        with connection.cursor() as cursor:
            eigenaar = huidige_rol(cursor).rol
            with self.assertRaises(DbRolFout):
                backup_rol_inrichten(cursor, eigenaar, None)

    def test_command_richt_backup_rol_in_naast_app_rol(self) -> None:
        app = f"test_app_{uuid.uuid4().hex[:10]}"
        uit = StringIO()
        try:
            with patch.dict(
                "os.environ",
                {
                    "DATABASE_URL_APP": f"postgres://{app}:geheim-app@db:5432/x",
                    "DATABASE_URL_BACKUP": f"postgres://{self.rol}:geheim-backup@db:5432/x",
                },
            ):
                call_command("db_rol_inrichten", stdout=uit)
        finally:
            with connection.cursor() as cursor:
                cursor.execute(f'DROP OWNED BY "{app}"')
                cursor.execute(f'DROP ROLE IF EXISTS "{app}"')
        self.assertIn(f"Backup-rol {self.rol}", uit.getvalue())
        self.assertNotIn("geheim", uit.getvalue())


class DbRolCommandZonderPostgresTests(SimpleTestCase):
    databases = {"default"}

    def test_inrichten_zonder_env_faalt_op_postgres_en_slaat_over_op_sqlite(self) -> None:
        uit = StringIO()
        with patch.dict("os.environ", {"DATABASE_URL_APP": ""}):
            if connection.vendor == "postgresql":
                with self.assertRaises(CommandError):
                    call_command("db_rol_inrichten", stdout=uit)
            else:
                call_command("db_rol_inrichten", stdout=uit)
                self.assertIn("Geen PostgreSQL", uit.getvalue())

    def test_controleer_slaat_over_zonder_postgres(self) -> None:
        if connection.vendor == "postgresql":
            self.skipTest("Alleen voor SQLite.")
        uit = StringIO()
        call_command("db_rol_controleer", stdout=uit)
        self.assertIn("overgeslagen", uit.getvalue())
