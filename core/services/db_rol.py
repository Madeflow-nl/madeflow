"""Aparte databaserol voor de app (ADR-0019 Regel 7).

De app, celery en cron verbinden met een rol zonder superuser, ``CREATEDB`` of ``CREATEROLE``.
Migraties en de backup draaien onder de eigenaarsrol (``DATABASE_URL_EIGENAAR``). De eigenaarsrol
richt de app-rol in met ``app_rol_inrichten``; ``entrypoint.prod.sh`` roept dat na elke migratie aan,
zodat ook nieuwe tabellen meteen de juiste rechten hebben.

De backup krijgt een eigen rol met alleen leesrecht (``backup_rol_inrichten``, lid van
``pg_read_all_data``), zodat geen app-proces of cronjob het eigenaarswachtwoord nodig heeft.

Tabellen in ``ALLEEN_TOEVOEGEN_TABELLEN`` krijgen voor de app-rol alleen ``SELECT`` en ``INSERT``
(het agent-logboek, ADR-0019 Regel 6). Een tabel staat daar pas als hij bestaat; een tabel die
(nog) niet bestaat wordt overgeslagen.
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db.backends.utils import CursorWrapper
from psycopg import sql

ALLEEN_TOEVOEGEN_TABELLEN: tuple[str, ...] = ("api_agentlogboek", "api_agentlogboekanker")


class DbRolFout(Exception):
    """De app-rol kan niet veilig ingericht worden."""


@dataclass(frozen=True)
class RolStatus:
    rol: str
    superuser: bool
    createrole: bool
    createdb: bool

    @property
    def veilig(self) -> bool:
        return not (self.superuser or self.createrole or self.createdb)


def huidige_rol(cursor: CursorWrapper) -> RolStatus:
    """Status van de rol waarmee deze verbinding werkt."""
    cursor.execute(
        "SELECT rolname, rolsuper, rolcreaterole, rolcreatedb FROM pg_roles"
        " WHERE rolname = current_user"
    )
    rij = cursor.fetchone()
    if rij is None:
        raise DbRolFout("Huidige rol niet gevonden in pg_roles.")
    return RolStatus(rol=rij[0], superuser=rij[1], createrole=rij[2], createdb=rij[3])


def _bestaande_tabellen(cursor: CursorWrapper, namen: tuple[str, ...]) -> list[str]:
    if not namen:
        return []
    cursor.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename = ANY(%s)",
        [list(namen)],
    )
    return sorted(r[0] for r in cursor.fetchall())


def app_rol_inrichten(
    cursor: CursorWrapper,
    rol: str,
    wachtwoord: str | None,
    alleen_toevoegen: tuple[str, ...] = ALLEEN_TOEVOEGEN_TABELLEN,
) -> list[str]:
    """Maak of herstel de app-rol en zet de rechten. Idempotent.

    Draait onder de eigenaarsrol. Geeft de tabellen terug die alleen-toevoegen zijn gezet.
    Weigert als ``rol`` de eigenaarsrol zelf is: dan zou de app alsnog eigenaar zijn.
    """
    if not rol:
        raise DbRolFout("Geen app-rol opgegeven.")
    eigenaar = huidige_rol(cursor).rol
    if rol == eigenaar:
        raise DbRolFout(
            "De app-rol is gelijk aan de eigenaarsrol; gebruik voor DATABASE_URL een eigen rol."
        )

    ident = sql.Identifier(rol)
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [rol])
    bestaat = cursor.fetchone() is not None
    beperking = sql.SQL(
        "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT"
    )
    if bestaat:
        cursor.execute(sql.SQL("ALTER ROLE {} WITH {}").format(ident, beperking))
    else:
        cursor.execute(sql.SQL("CREATE ROLE {} WITH {}").format(ident, beperking))
    if wachtwoord:
        cursor.execute(
            sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(ident, sql.Literal(wachtwoord))
        )

    cursor.execute("SELECT current_database()")
    database = sql.Identifier(cursor.fetchone()[0])
    eigenaar_ident = sql.Identifier(eigenaar)
    for opdracht in (
        "GRANT CONNECT, TEMPORARY ON DATABASE {db} TO {rol}",
        "GRANT USAGE ON SCHEMA public TO {rol}",
        "REVOKE CREATE ON SCHEMA public FROM {rol}",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {rol}",
        "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {rol}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {eig} IN SCHEMA public"
        " GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {rol}",
        "ALTER DEFAULT PRIVILEGES FOR ROLE {eig} IN SCHEMA public"
        " GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {rol}",
    ):
        cursor.execute(sql.SQL(opdracht).format(db=database, rol=ident, eig=eigenaar_ident))

    beschermd = _bestaande_tabellen(cursor, alleen_toevoegen)
    for tabel in beschermd:
        cursor.execute(
            sql.SQL("REVOKE UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON {} FROM {}").format(
                sql.Identifier(tabel), ident
            )
        )
        cursor.execute(
            sql.SQL("GRANT SELECT, INSERT ON {} TO {}").format(sql.Identifier(tabel), ident)
        )
    return beschermd


def backup_rol_inrichten(cursor: CursorWrapper, rol: str, wachtwoord: str | None) -> None:
    """Maak of herstel de backup-rol: inloggen en alles lezen, verder niets. Idempotent.

    Lid van ``pg_read_all_data`` (PostgreSQL 14+), dus ook nieuwe tabellen zijn meteen leesbaar.
    Weigert de eigenaarsrol: dan zou de backup-URL alsnog alles mogen.
    """
    if not rol:
        raise DbRolFout("Geen backup-rol opgegeven.")
    if rol == huidige_rol(cursor).rol:
        raise DbRolFout(
            "De backup-rol is gelijk aan de eigenaarsrol; gebruik voor DATABASE_URL_BACKUP een eigen rol."
        )
    ident = sql.Identifier(rol)
    cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [rol])
    bestaat = cursor.fetchone() is not None
    beperking = sql.SQL(
        "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS INHERIT"
    )
    if bestaat:
        cursor.execute(sql.SQL("ALTER ROLE {} WITH {}").format(ident, beperking))
    else:
        cursor.execute(sql.SQL("CREATE ROLE {} WITH {}").format(ident, beperking))
    if wachtwoord:
        cursor.execute(
            sql.SQL("ALTER ROLE {} WITH PASSWORD {}").format(ident, sql.Literal(wachtwoord))
        )
    cursor.execute("SELECT current_database()")
    database = sql.Identifier(cursor.fetchone()[0])
    cursor.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(database, ident))
    cursor.execute(sql.SQL("REVOKE CREATE ON SCHEMA public FROM {}").format(ident))
    cursor.execute(sql.SQL("GRANT pg_read_all_data TO {}").format(ident))
