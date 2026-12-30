"""Gelijktijdigheid op de ketting: twee mensen die tegelijk dezelfde la afsluiten.

Dit is de test die alleen op de echte database iets bewijst. De rij-vergrendeling
(``select_for_update`` op de tenant-rij) laat de tweede transactie wachten tot de
eerste klaar is; SQLite kan dat niet en geeft "database is locked", dus daar slaan
we hem over.

Draaien op Postgres:
    docker compose -f docker-compose.dev.yml run --rm \\
        -e DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test \\
        -e DATABASE_URL=postgres://bakery:bakery@db:5432/bakery_backoffice \\
        web sh -lc 'python manage.py test kassa.tests_services_kastelling_gelijktijdig'
"""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.db import connection, connections
from django.test import TransactionTestCase

from core.models import Tenant
from kassa.models import Kastelling
from kassa.services.kastelling import (
    KastellingKettingError,
    sla_telling_op,
)

TELMOMENT = datetime(2026, 7, 7, 18, 0, tzinfo=UTC)


@unittest.skipUnless(
    connection.vendor == "postgresql",
    "Rij-vergrendeling is alleen op de echte database te toetsen (SQLite lockt de hele file).",
)
class KettingGelijktijdigTests(TransactionTestCase):
    """Twee tellingen tegelijk, op een database die rij-vergrendeling kent."""

    def setUp(self) -> None:
        super().setUp()
        # TransactionTestCase leegt de database echt, dus de bakkerij hier zelf
        # neerzetten in plaats van de singleton uit de migraties te lenen.
        self.tenant = Tenant.objects.create(name="Telbakkerij", slug="telbakkerij")

    def _sla_op(self, index: int) -> str:
        """Alle workers slaan hetzelfde geopende eerste-tellingformulier op."""
        try:
            sla_telling_op(
                tenant=self.tenant,
                actor=None,
                geteld_op=TELMOMENT + timedelta(seconds=index),
                coupures={"5000": 1},
                bankafdracht=Decimal("0.00"),
                reden="Gelijktijdig geprobeerd.",
                meldgrens=Decimal("10.00"),
                verwacht_vanaf_moment=None,
                startbedrag=Decimal("0.00"),
                beginmoment=TELMOMENT - timedelta(days=1),
            )
        except KastellingKettingError:
            return "geweigerd"
        return "opgeslagen"

    def _parallel(self, taak: Any, aantal: int) -> list[Any]:
        """Voer *taak* met *aantal* threads tegelijk uit; elke thread eigen verbinding."""

        def wikkel(index: int) -> Any:
            try:
                return taak(index)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=aantal) as pool:
            return list(pool.map(wikkel, range(aantal)))

    def test_maar_een_van_twee_eerste_tellingen_slaagt(self) -> None:
        """Zonder het slot zouden beide "geen vorige telling" zien en de la dubbel tellen."""
        uitkomsten = self._parallel(self._sla_op, 2)

        self.assertEqual(uitkomsten.count("opgeslagen"), 1, uitkomsten)
        self.assertEqual(Kastelling.objects.for_tenant(self.tenant).count(), 1)

    def test_vier_tegelijk_geeft_ook_maar_een_schakel(self) -> None:
        uitkomsten = self._parallel(self._sla_op, 4)

        self.assertEqual(uitkomsten.count("opgeslagen"), 1, uitkomsten)
        self.assertEqual(Kastelling.objects.for_tenant(self.tenant).count(), 1)
