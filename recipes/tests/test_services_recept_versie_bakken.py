"""Bakdagen en stuks per receptversie uit de ovenmeldingen (ADR-0023, COMMIT_B12)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from production.models import GemeldeBak
from products.models import Product
from recipes.models import Recipe
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_proef import versies_overzicht
from recipes.services.recept_versie_bakken import gebakken_per_versie


def _moment(dag: date, uur: int) -> datetime:
    return timezone.make_aware(datetime(dag.year, dag.month, dag.day, uur))


class GebakkenPerVersieTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(tenant=self.tenant, name="Bakbrood")
        self.product = Product.objects.create(
            tenant=self.tenant, name="Bakbrood", recipe=self.recept
        )
        self.dag = date(2026, 11, 20)
        self.wissel = _moment(self.dag, 12)
        self.v1 = self._versie(
            1, RecipeVersionStatus.EERDER, _moment(self.dag, 0) - timedelta(days=10), self.wissel
        )
        self.v2 = self._versie(2, RecipeVersionStatus.IN_GEBRUIK, self.wissel, None)
        self.proef = self._versie(3, RecipeVersionStatus.PROEF, None, None)
        self.teller = 0

    def _versie(
        self, nummer: int, status: str, van: datetime | None, tot: datetime | None
    ) -> RecipeVersion:
        return RecipeVersion.objects.create(
            tenant=self.tenant,
            recipe=self.recept,
            nummer=nummer,
            status=status,
            in_gebruik_van=van,
            in_gebruik_tot=tot,
        )

    def _bak(self, product: Product, op: datetime, aantal: int) -> None:
        self.teller += 1
        GemeldeBak.objects.create(
            tenant=product.tenant,
            product=product,
            bakdatum=timezone.localtime(op).date(),
            aantal=aantal,
            bak_id=f"bak-{self.teller}",
            afgerond_op=op,
        )

    def test_bak_hoort_bij_de_versie_in_wiens_venster_hij_afgerond_werd(self) -> None:
        self._bak(self.product, _moment(self.dag - timedelta(days=1), 8), 10)
        self._bak(self.product, _moment(self.dag, 8), 5)  # ochtend wisseldag: nog v1
        self._bak(self.product, _moment(self.dag, 14), 7)  # middag wisseldag: al v2
        self._bak(self.product, _moment(self.dag + timedelta(days=2), 8), 3)

        uitkomst = gebakken_per_versie(self.recept)

        self.assertEqual(
            uitkomst[self.v1.pk], {"dagen": 2, "stuks": 15, "laatste": self.dag.isoformat()}
        )
        self.assertEqual(
            uitkomst[self.v2.pk],
            {"dagen": 2, "stuks": 10, "laatste": (self.dag + timedelta(days=2)).isoformat()},
        )
        self.assertNotIn(self.proef.pk, uitkomst)

    def test_variant_zonder_eigen_recept_telt_mee_ander_recept_niet(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant, name="Bakbrood klein", parent=self.product
        )
        ander = Product.objects.create(
            tenant=self.tenant,
            name="Ander",
            recipe=Recipe.objects.create(tenant=self.tenant, name="Ander"),
        )
        self._bak(variant, _moment(self.dag, 14), 4)
        self._bak(ander, _moment(self.dag, 14), 99)

        self.assertEqual(gebakken_per_versie(self.recept)[self.v2.pk]["stuks"], 4)

    def test_versielijst_draagt_de_telling_mee(self) -> None:
        self._bak(self.product, _moment(self.dag, 14), 7)
        per_id = {v["id"]: v["gebakken"] for v in versies_overzicht(self.recept)}
        self.assertEqual(per_id[self.v2.pk]["stuks"], 7)
        self.assertEqual(per_id[self.v1.pk], {"dagen": 0, "stuks": 0, "laatste": None})
        self.assertIsNone(per_id[self.proef.pk])
