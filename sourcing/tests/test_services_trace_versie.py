"""Trace rekent met de receptversie die op de bakdag gold (ADR-0023, R16i deel 4a).

Opzet en helpers uit ``test_services_massabalans_versie.py`` (80 % water en zonder zaden vanaf
de ingangsdatum).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext

from sourcing.models import Levering, Leveringsregel, LeveringStatus, Supplier
from sourcing.services.trace import trace_terug, trace_vooruit
from sourcing.tests.test_services_massabalans_versie import INGANG, SCHRIJVEN, VersieOpzet


class TracePerVersieTests(VersieOpzet):
    def test_trace_schrijft_niets(self) -> None:
        self._nieuwe_versie()
        with CaptureQueriesContext(connection) as ctx:
            trace_terug(self.tenant, self.product, INGANG)
        schrijft = [
            q["sql"] for q in ctx.captured_queries if q["sql"].lstrip().startswith(SCHRIJVEN)
        ]
        self.assertEqual(schrijft, [])

    def test_trace_terug_noemt_de_grammen_van_de_versie_van_de_bakdag(self) -> None:
        self._nieuwe_versie()

        def gram(dag: date) -> Decimal:
            uitkomst = trace_terug(self.tenant, self.product, dag)
            return next(
                i.gram_per_stuk
                for i in uitkomst.ingredienten
                if i.ingredient_id == self.bio_ingredient.id
            )

        def ids(dag: date) -> set[int]:
            return {
                i.ingredient_id for i in trace_terug(self.tenant, self.product, dag).ingredienten
            }

        self.assertEqual(gram(INGANG - timedelta(days=1)), self._live_bloem(1))
        self.assertLess(gram(INGANG), self._live_bloem(1))
        self.assertIn(self.zaden.id, ids(INGANG - timedelta(days=1)))
        self.assertNotIn(self.zaden.id, ids(INGANG))

    def test_trace_vooruit_kijkt_per_bakdag_naar_de_versie(self) -> None:
        """De zaden zitten vanaf de ingangsdatum niet meer in het brood."""
        self._nieuwe_versie()
        supplier = Supplier.objects.create(tenant=self.tenant, name="Zadenmolen")

        def zaden_levering(dag: date) -> Levering:
            levering = Levering.objects.create(
                tenant=self.tenant,
                supplier=supplier,
                leveringsdatum=dag,
                status=LeveringStatus.BEVESTIGD,
            )
            Leveringsregel.objects.create(
                levering=levering,
                ingredient=self.zaden,
                ruwe_naam="Zaden",
                hoeveelheid=Decimal("5"),
                eenheid="kg",
                is_organic=True,
            )
            return levering

        # Het venster loopt tot de volgende levering (anders tot vandaag, vóór de ingang).
        levering = zaden_levering(INGANG)
        zaden_levering(INGANG + timedelta(days=5))

        def producten() -> list[int]:
            vooruit = trace_vooruit(self.tenant, levering)
            return [p.product_id for i in vooruit.ingredienten for p in i.producten]

        self._bestel(INGANG + timedelta(days=1))
        self.assertEqual(producten(), [])  # gebakken met de versie zonder zaden

        # Vóór de ingangsdatum zaten ze er nog in; een levering van eerder telt die dag mee.
        levering.leveringsdatum = INGANG - timedelta(days=3)
        levering.save(update_fields=["leveringsdatum"])
        self._bestel(INGANG - timedelta(days=1))
        self.assertEqual(producten(), [self.product.id])
