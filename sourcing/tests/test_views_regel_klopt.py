"""Endpoint-tests voor de 'Regel klopt'-actie (pakbon-intake hardening C6)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, Supplier


class PakbonRegelKloptTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Eierboer C6")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="C6 eieren")
        self.regel = self._regel(self.tenant, self.supplier)

    def _regel(self, tenant: Any, supplier: Supplier) -> Leveringsregel:
        levering = Levering.objects.create(tenant=tenant, supplier=supplier)
        return Leveringsregel.objects.create(
            levering=levering, ruwe_naam="Eieren", hoeveelheid=Decimal("30"), eenheid="stuks"
        )

    def _url(self, regel: Leveringsregel) -> str:
        return reverse("sourcing:pakbon_regel_klopt", args=[regel.levering_id, regel.pk])

    def _post(self, regel: Leveringsregel, payload: dict[str, object]) -> Any:
        return self.client.post(
            self._url(regel), data=json.dumps(payload), content_type="application/json"
        )

    def test_bevestigt_koppelt_en_zet_netto(self) -> None:
        resp = self._post(
            self.regel,
            {"ingredient_id": self.ingredient.pk, "is_organic": True, "inhoud_per_stuk": "60"},
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        self.assertTrue(body["gekoppeld"])
        self.assertEqual(Decimal(body["netto_gewicht_g"]), Decimal("1800"))

    def test_onbekend_ingredient_400(self) -> None:
        resp = self._post(self.regel, {"ingredient_id": 999999})

        self.assertEqual(resp.status_code, 400)

    def test_andere_tenant_404(self) -> None:
        ander_supplier = Supplier.objects.create(tenant=self.other_tenant, name="Vreemd")
        vreemd = self._regel(self.other_tenant, ander_supplier)

        resp = self._post(vreemd, {"ingredient_id": self.ingredient.pk})

        self.assertEqual(resp.status_code, 404)
