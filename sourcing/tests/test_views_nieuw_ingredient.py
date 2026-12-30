"""Endpoint-tests voor nieuw-ingredient-aanmaak vanuit de review (pakbon-intake hardening C5)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, Supplier


class PakbonRegelNieuwIngredientTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Eierboer C5")
        self.regel = self._regel(self.tenant, self.supplier)

    def _regel(self, tenant: Any, supplier: Supplier) -> Leveringsregel:
        levering = Levering.objects.create(tenant=tenant, supplier=supplier)
        return Leveringsregel.objects.create(
            levering=levering, ruwe_naam="Eieren", hoeveelheid=Decimal("30"), eenheid="stuks"
        )

    def _url(self, regel: Leveringsregel) -> str:
        return reverse("sourcing:pakbon_regel_nieuw_ingredient", args=[regel.levering_id, regel.pk])

    def _post(self, regel: Leveringsregel, payload: dict[str, object]) -> Any:
        return self.client.post(
            self._url(regel), data=json.dumps(payload), content_type="application/json"
        )

    def test_maakt_en_koppelt(self) -> None:
        resp = self._post(self.regel, {"naam": "C5 bio eieren", "is_organic": True})

        self.assertEqual(resp.status_code, 200, resp.content)
        ingredient = Ingredient.objects.get(tenant=self.tenant, name="C5 bio eieren")
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.ingredient, ingredient)

    def test_stuks_profiel_zet_netto(self) -> None:
        resp = self._post(self.regel, {"naam": "C5 bio eieren", "gewicht_per_stuk_g": "60"})

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Decimal(resp.json()["netto_gewicht_g"]), Decimal("1800"))

    def test_duplicaat_naam_geeft_400_met_suggestie(self) -> None:
        bestaand = Ingredient.objects.create(tenant=self.tenant, name="C5 dubbeltest")

        resp = self._post(self.regel, {"naam": "c5 dubbeltest"})  # zelfde naam, andere casing

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["suggestie_ingredient_id"], bestaand.pk)
        self.regel.refresh_from_db()
        self.assertIsNone(self.regel.ingredient)

    def test_andere_tenant_regel_404(self) -> None:
        ander_supplier = Supplier.objects.create(tenant=self.other_tenant, name="Vreemd")
        vreemd = self._regel(self.other_tenant, ander_supplier)

        resp = self._post(vreemd, {"naam": "Eieren"})

        self.assertEqual(resp.status_code, 404)
        self.assertFalse(Ingredient.objects.filter(tenant=self.other_tenant).exists())
