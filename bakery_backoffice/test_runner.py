"""Testrunner die de gemigreerde SQLite-testdatabase bewaart tussen runs.

Elke testrun bouwt de testdatabase op uit alle migraties (~700 bestanden, ~90 s). Deze runner
doet dat één keer en bewaart het resultaat als bestand onder een sleutel die uit de inhoud van
alle migraties bestaat. Komt er een migratie bij of verandert er één, dan is de sleutel anders
en wordt er opnieuw gemigreerd. Er is dus geen oude database die ongemerkt blijft hangen.

Alleen voor SQLite met een in-memory testdatabase (de standaard in settings.test). Bij elke
andere database (Postgres via DATABASE_URL) doet de runner niets anders dan DiscoverRunner.

Cache-map: ``$MADEFLOW_TESTDB_CACHE`` of ``~/.cache/madeflow-testdb``. De sleutel hangt van de
inhoud af, dus worktrees delen dezelfde cache. Uitzetten: ``MADEFLOW_TESTDB_CACHE=off``.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import django
from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import connections
from django.test.runner import (  # type: ignore[attr-defined]
    DiscoverRunner,
    ParallelTestSuite,
    _init_worker,
)

# Opruimen: bewaar altijd de recentste bestanden, en gooi een ouder bestand pas weg als het een
# paar dagen niet gebruikt is. Worktrees met andere migraties delen de map; een run in de ene
# worktree mag het bestand dat een andere run net opent niet weggooien.
_HOUD_AANTAL = 12
_HOUD_DAGEN = 3


def _cache_dir() -> Path | None:
    waarde = os.environ.get("MADEFLOW_TESTDB_CACHE", "")
    if waarde.lower() in {"off", "0", "uit"}:
        return None
    pad = Path(waarde) if waarde else Path.home() / ".cache" / "madeflow-testdb"
    try:
        pad.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return pad


def _schema_sleutel(alias: str) -> str:
    """Hash over alles wat de gemigreerde database bepaalt."""
    h = hashlib.sha256()
    h.update(f"django={django.__version__};sqlite={sqlite3.sqlite_version};alias={alias}".encode())
    h.update(repr(sorted(settings.MIGRATION_MODULES.items())).encode())
    for config in sorted(apps.get_app_configs(), key=lambda c: c.label):
        h.update(f"\napp={config.label}".encode())
        map_ = Path(config.path) / "migrations"
        if not map_.is_dir():
            continue
        for bestand in sorted(map_.rglob("*.py")):
            h.update(str(bestand.relative_to(map_)).encode())
            h.update(bestand.read_bytes())
    return h.hexdigest()[:20]


def _ruim_op(map_: Path, houd: Path) -> None:
    grens = time.time() - _HOUD_DAGEN * 86400
    try:
        bestanden = sorted(map_.glob("*.sqlite3"), key=lambda p: p.stat().st_mtime, reverse=True)
        for oud in bestanden[_HOUD_AANTAL:]:
            if oud != houd and oud.stat().st_mtime < grens:
                oud.unlink(missing_ok=True)
    except OSError:
        pass  # opruimen is bijzaak; een gelijktijdige run kan net iets weghalen


def _cachebare_sqlite(connection: Any) -> bool:
    if connection.vendor != "sqlite":
        return False
    if connection.settings_dict.get("TEST", {}).get("MIGRATE") is False:
        return False
    return bool(connection.creation.is_in_memory_db(connection.creation._get_test_db_name()))


def _maak_create_test_db(connection: Any, cache_map: Path) -> Callable[..., str]:
    creation = connection.creation
    origineel = creation.create_test_db

    def create_test_db(
        verbosity: int = 1, autoclobber: bool = False, serialize: bool = True, keepdb: bool = False
    ) -> str:
        cachebestand = cache_map / f"{connection.alias}-{_schema_sleutel(connection.alias)}.sqlite3"
        bron = None
        if not keepdb:
            try:
                # Eerst openen, vóór er iets verandert: lukt dat niet (bestand weg, kapot),
                # dan gewoon migreren zoals zonder cache.
                bron = sqlite3.connect(f"file:{cachebestand}?mode=ro", uri=True)
                bron.execute("SELECT count(*) FROM django_migrations").fetchone()
            except sqlite3.Error:
                if bron is not None:
                    bron.close()
                bron = None
        if bron is None:
            naam: str = origineel(verbosity, autoclobber, serialize, keepdb)
            # Na de migraties, vóór er een test draait: precies wat we willen bewaren.
            # createcachetable heeft al gedraaid; dat is idempotent, dus mag mee in de cache.
            tijdelijk = cachebestand.with_suffix(f".{os.getpid()}.tmp")
            doel = sqlite3.connect(tijdelijk)
            try:
                connection.connection.backup(doel)
            finally:
                doel.close()
            os.replace(tijdelijk, cachebestand)
            _ruim_op(cache_map, cachebestand)
            return naam

        # Cache-treffer: zelfde stappen als BaseDatabaseCreation.create_test_db, maar de
        # migraties vervangen door het terugzetten van de bewaarde database.
        naam = str(creation._get_test_db_name())
        if verbosity >= 1:
            weergave = creation._get_database_display_str(verbosity, naam)
            creation.log(
                f"Creating test database for alias {weergave} from cache {cachebestand.name}..."
            )
        creation._create_test_db(verbosity, autoclobber, keepdb)
        connection.close()
        settings.DATABASES[connection.alias]["NAME"] = naam
        connection.settings_dict["NAME"] = naam
        connection.ensure_connection()
        try:
            bron.backup(connection.connection)
        finally:
            bron.close()
        if serialize:
            connection._test_serialized_contents = creation.serialize_db_to_string()
        call_command("createcachetable", database=connection.alias)
        connection.ensure_connection()
        try:
            os.utime(cachebestand)  # recent gebruikt: niet opruimen
        except OSError:
            pass
        return naam

    return create_test_db


def _spiegels() -> dict[str, str]:
    """Aliassen die in tests een spiegel zijn (``TEST["MIRROR"]``), met hun bron."""
    databases: dict[str, dict[str, Any]] = settings.DATABASES
    return {
        alias: str(config["TEST"]["MIRROR"])
        for alias, config in databases.items()
        if (config.get("TEST") or {}).get("MIRROR")
    }


# django-ratelimit telt per venster dat op de klok is uitgelijnd (``_get_window`` met
# ``time.time()``). Valt een test met RATELIMIT_ENABLE=True over een venstergrens, dan begint de
# teller opnieuw en blijft de rem uit: onder ``--parallel`` gaf dat elke volle run een andere
# rode ratelimit-test (12 dec 2026). In tests staat de klok van ratelimit daarom stil; alle
# pogingen van een test vallen in één venster. Een test die het venster wil laten verlopen,
# patcht ``django_ratelimit.core.time`` zelf (zie shop/tests_invoice_pay.py).
RATELIMIT_KLOK = 1_800_000_000


class _StilstaandeRatelimitKlok:
    @staticmethod
    def time() -> float:
        return float(RATELIMIT_KLOK)


def zet_ratelimit_klok_stil() -> None:
    import django_ratelimit.core as ratelimit_core

    ratelimit_core.time = _StilstaandeRatelimitKlok


def _init_worker_met_spiegels(
    counter: Any,
    initial_settings: Any = None,
    serialized_contents: Any = None,
    process_setup: Any = None,
    process_setup_args: Any = None,
    debug_mode: Any = None,
    used_aliases: Any = None,
) -> None:
    """Zoals Django's ``_init_worker``, maar een spiegel wijst naar de kopie van zijn bron.

    Django zoekt per werker een kopie van elke gebruikte database, ook van een spiegel; die
    bestaat niet ("unable to open database file"). Zo de tweede verbinding ``tokens`` van de
    Exact-tokenketen (settings.test). In de werker wijst de spiegel daarom naar de kopie van
    zijn bron, net als in een run zonder ``--parallel``.
    """
    zet_ratelimit_klok_stil()
    spiegels = _spiegels()
    eigen = set(used_aliases) if used_aliases is not None else set(settings.DATABASES)
    _init_worker(
        counter,
        initial_settings,
        serialized_contents,
        process_setup,
        process_setup_args,
        debug_mode,
        eigen - set(spiegels),
    )
    for alias, bron in spiegels.items():
        connections[alias].close()
        connections[alias].settings_dict["NAME"] = connections[bron].settings_dict["NAME"]


class ParallelMetSpiegels(ParallelTestSuite):
    init_worker = _init_worker_met_spiegels


class CachedMigrationsRunner(DiscoverRunner):
    parallel_test_suite = ParallelMetSpiegels

    def setup_test_environment(self, **kwargs: Any) -> None:
        super().setup_test_environment(**kwargs)
        zet_ratelimit_klok_stil()  # ook in een run zonder --parallel; werkers doen het zelf

    def setup_databases(self, **kwargs: Any) -> Any:
        cache_map = _cache_dir()
        if cache_map is not None:
            for alias in connections:
                connection = connections[alias]
                if _cachebare_sqlite(connection):
                    nieuw = _maak_create_test_db(connection, cache_map)
                    connection.creation.create_test_db = nieuw  # type: ignore[method-assign]
        return super().setup_databases(**kwargs)
