"""Massabalans-koppeling via de product-API: lezen, zetten, wissen en de weigeringen."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from products.models import Product
from recipes.models import Ingredient, Recipe


class ProductMassabalansKoppelingTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.zak = Product.objects.create(
            tenant=self.tenant,
            name="Testmeel 20 kg",
            is_active=True,
            vat_category=self.vat_laag,
            weight_grams=20000,
            biologisch=True,
            bio_landbouw="eu",
        )
        self.meel = Ingredient.objects.create(tenant=self.tenant, name="Testmeel", is_organic=True)

    def _zet(self, waarde: int | None) -> Any:
        return self.api.patch(_url(self.zak.pk), {"massabalans_ingredient": waarde}, format="json")

    def test_zetten_lezen_en_wissen(self) -> None:
        self.assertEqual(self._zet(self.meel.pk).status_code, 200)
        self.assertEqual(
            self.api.get(_url(self.zak.pk)).json()["massabalans_ingredient"], self.meel.pk
        )

        self.assertEqual(self._zet(None).status_code, 200)
        self.zak.refresh_from_db()
        self.assertIsNone(self.zak.massabalans_ingredient_id)

    def test_ingredient_van_andere_tenant_is_400(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-massabalans-api")
        vreemd = Ingredient.objects.create(tenant=ander, name="Vreemd meel", is_organic=True)

        resp = self._zet(vreemd.pk)

        self.assertEqual(resp.status_code, 400)
        self.assertIn("massabalans_ingredient", resp.json())
        self.zak.refresh_from_db()
        self.assertIsNone(self.zak.massabalans_ingredient_id)

    def test_niet_bio_product_aan_bio_ingredient_is_400(self) -> None:
        Product.objects.filter(pk=self.zak.pk).update(biologisch=False, bio_landbouw="")

        self.assertEqual(self._zet(self.meel.pk).status_code, 400)

    def test_recept_en_koppeling_samen_is_400(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Testbrood", final_weight=Decimal("800")
        )

        resp = self.api.patch(
            _url(self.zak.pk),
            {"recipe": recept.pk, "massabalans_ingredient": self.meel.pk},
            format="json",
        )

        self.assertEqual(resp.status_code, 400)
        self.assertIn("massabalans_ingredient", resp.json())

    def test_uitgezet_ingredient_blokkeert_een_gewone_wijziging_niet(self) -> None:
        Product.objects.filter(pk=self.zak.pk).update(massabalans_ingredient=self.meel)
        Ingredient.objects.filter(pk=self.meel.pk).update(is_active=False)

        resp = self.api.patch(_url(self.zak.pk), {"is_active": False}, format="json")

        self.assertEqual(resp.status_code, 200, resp.content)

    def test_productlijst_vraagt_niet_per_gekoppeld_product_een_query(self) -> None:
        Product.objects.filter(pk=self.zak.pk).update(massabalans_ingredient=self.meel)
        self.api.get(_url())  # opwarmen: de eerste aanroep doet één query extra
        with CaptureQueriesContext(connection) as een:
            self.api.get(_url())
        for n in range(3):
            Product.objects.create(
                tenant=self.tenant,
                name=f"Testmeel extra {n}",
                is_active=True,
                vat_category=self.vat_laag,
                massabalans_ingredient=self.meel,
            )

        with CaptureQueriesContext(connection) as vier:
            self.api.get(_url())

        self.assertEqual(len(vier), len(een))
