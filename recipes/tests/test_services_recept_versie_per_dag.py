"""Tests voor welke receptversie op welke dag gold (ADR-0023, R16i deel 4a)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from recipes.models import Recipe
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_in_gebruik import neem_in_gebruik
from recipes.services.recept_proef import maak_proef
from recipes.services.recept_versie import bouw_snapshot
from recipes.services.recept_versie_dag import Versiestand, geplande_tot, met_versiegetallen
from recipes.services.recept_versie_per_dag import versies_per_dag
from recipes.tests.test_services_recept_versie import VersieBasis

VANDAAG = date(2026, 5, 6)  # FrozenTimeMixin


def _om(dag: date) -> datetime:
    return timezone.make_aware(datetime(dag.year, dag.month, dag.day, 9))


class VersiesPerDagTests(FrozenTimeMixin, VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])

    def _versie(
        self, recept: Recipe, nummer: int, status: str, van: date, ingang: date | None = None
    ) -> RecipeVersion:
        return RecipeVersion.objects.create(
            tenant=self.tenant,
            recipe=recept,
            nummer=nummer,
            status=status,
            snapshot=bouw_snapshot(recept),
            in_gebruik_van=_om(van),
            ingangsdatum=ingang,
        )

    def test_per_recept_de_versie_van_die_dag_subrecept_eerst(self) -> None:
        brood_1 = self._versie(self.brood, 1, RecipeVersionStatus.EERDER, date(2026, 4, 1))
        self._versie(
            self.brood, 2, RecipeVersionStatus.IN_GEBRUIK, date(2026, 4, 1), date(2026, 5, 1)
        )
        desem_1 = self._versie(self.desem, 1, RecipeVersionStatus.EERDER, date(2026, 4, 1))
        self._versie(self.desem, 2, RecipeVersionStatus.IN_GEBRUIK, date(2026, 4, 20))

        dagen = [date(2026, 3, 31), date(2026, 4, 10), date(2026, 4, 25), date(2026, 5, 1)]
        self.assertEqual(
            versies_per_dag(self.tenant, [self.brood.pk], dagen),
            {
                # vóór de eerste versie: niets vastgelegd, dus de tabellen
                date(2026, 4, 10): (desem_1, brood_1),
                date(2026, 4, 25): (brood_1,),
                # op de ingangsdatum geldt de nieuwe versie (in gebruik = de tabellen)
            },
        )

    def test_geplande_versie_vanaf_de_ingangsdatum(self) -> None:
        ingang = VANDAAG + timedelta(days=3)
        proef = maak_proef(self.brood, "gepland")
        proef.snapshot["recept"]["notes"] = "anders"
        proef.save()
        neem_in_gebruik(proef, ingang)
        proef.refresh_from_db()

        uitkomst = versies_per_dag(
            self.tenant,
            [self.brood.pk],
            [ingang - timedelta(days=1), ingang, ingang + timedelta(days=1)],
        )
        self.assertEqual(uitkomst, {ingang: (proef,), ingang + timedelta(days=1): (proef,)})

    def test_schakelaar_uit_of_andere_bakkerij_geeft_niets(self) -> None:
        self._versie(self.brood, 1, RecipeVersionStatus.EERDER, date(2026, 4, 1))
        self._versie(self.brood, 2, RecipeVersionStatus.IN_GEBRUIK, date(2026, 5, 1))
        dag = [date(2026, 4, 10)]
        self.assertEqual(versies_per_dag(self.other_tenant, [self.brood.pk], dag), {})
        self.tenant.receptversies_aan = False
        self.assertEqual(versies_per_dag(self.tenant, [self.brood.pk], dag), {})

    def test_querytelling_hangt_niet_af_van_het_aantal_dagen(self) -> None:
        self._versie(self.brood, 1, RecipeVersionStatus.EERDER, date(2026, 4, 1))
        self._versie(self.brood, 2, RecipeVersionStatus.IN_GEBRUIK, date(2026, 5, 1))

        def tel(n: int) -> int:
            dagen = [date(2026, 4, 1) + timedelta(days=d) for d in range(n)]
            with CaptureQueriesContext(connection) as ctx:
                versies_per_dag(self.tenant, [self.brood.pk], dagen)
            return len(ctx.captured_queries)

        self.assertEqual(tel(1), tel(40))

    def test_geplande_tot_splitst_geldig_en_botsend(self) -> None:
        ingang = VANDAAG + timedelta(days=3)
        proef = maak_proef(self.brood, "gepland")
        proef.snapshot["recept"]["notes"] = "anders"
        proef.save()
        neem_in_gebruik(proef, ingang)
        proef.refresh_from_db()
        ids = [self.brood.pk, self.desem.pk]
        self.assertEqual(geplande_tot(self.tenant, ids, ingang - timedelta(days=1)), ([], []))
        self.assertEqual(geplande_tot(self.tenant, ids, ingang), ([proef], []))
        Recipe.objects.filter(pk=self.brood.pk).update(notes="buiten het scherm")
        self.assertEqual(geplande_tot(self.tenant, ids, ingang), ([], [proef]))

    def test_met_versiegetallen_is_een_kopie_met_de_getallen_van_de_versie(self) -> None:
        from products.models import Product

        product = Product.objects.create(
            tenant=self.tenant, name="V-broodje", sku="VB1", weight_grams=650, recipe=self.brood
        )
        stand = Versiestand(producten={self.brood.pk: {product.pk: {"weight_grams": 500}}})
        kopie = met_versiegetallen(product, stand)
        self.assertEqual((kopie.weight_grams, product.weight_grams), (500, 650))
        product.refresh_from_db()
        self.assertEqual(product.weight_grams, 650)  # niets opgeslagen
        self.assertIs(met_versiegetallen(product, Versiestand()), product)
