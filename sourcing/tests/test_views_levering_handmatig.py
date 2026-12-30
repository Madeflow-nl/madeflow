"""Tests voor de voordeur van het met de hand invoeren van een levering."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

from django.urls import reverse

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, LeveringBron, LeveringStatus, Supplier


class LeveringHandmatigViewTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("sourcing:levering_handmatig_aanmaken")
        self.ingredient = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")
        self.vandaag = self.FIXED_NOW.date()

    def _payload(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "supplier_naam": "Landgoud",
            "leveringsdatum": self.vandaag.isoformat(),
            "regels": [
                {
                    "ingredient_id": self.ingredient.pk,
                    "hoeveelheid": "4",
                    "eenheid": "zak",
                    "inhoud_per_stuk": "25",
                    "inhoud_eenheid": "kg",
                }
            ],
        }
        data.update(overrides)
        return data

    def _post(self, payload: dict[str, Any]) -> Any:
        return self.client.post(self.url, data=json.dumps(payload), content_type="application/json")

    def test_invoeren_maakt_een_bevestigde_levering(self) -> None:
        resp = self._post(self._payload())

        self.assertEqual(resp.status_code, 201, resp.content)
        levering = Levering.objects.get()
        self.assertEqual(levering.tenant, self.tenant)
        self.assertEqual(levering.bron, LeveringBron.HAND)
        self.assertEqual(levering.status, LeveringStatus.BEVESTIGD)
        self.assertEqual(levering.regels.count(), 1)

    def test_antwoord_bevat_wat_het_scherm_toont(self) -> None:
        resp = self._post(self._payload())

        body = resp.json()
        self.assertEqual(body["leverancier"], "Landgoud")
        self.assertEqual(body["leveringsdatum"], self.vandaag.isoformat())
        self.assertEqual(body["regels"], 1)

    def test_bestaande_leverancier_op_id(self) -> None:
        supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders")
        payload = self._payload(supplier_id=supplier.pk)
        payload.pop("supplier_naam")

        resp = self._post(payload)

        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(Levering.objects.get().supplier, supplier)

    def test_leverancier_van_andere_tenant_is_onbekend(self) -> None:
        andere_tenant = Tenant.objects.create(name="Andere bakker", slug="andere-bakker-view")
        vreemd = Supplier.objects.create(tenant=andere_tenant, name="Vreemd")
        payload = self._payload(supplier_id=vreemd.pk)
        payload.pop("supplier_naam")

        resp = self._post(payload)

        self.assertEqual(resp.status_code, 400)
        self.assertFalse(Levering.objects.exists())

    def test_toekomstige_datum_wordt_geweigerd(self) -> None:
        morgen = (self.vandaag + timedelta(days=1)).isoformat()

        resp = self._post(self._payload(leveringsdatum=morgen))

        self.assertEqual(resp.status_code, 400)
        self.assertIn("toekomst", resp.json()["error"])
        self.assertFalse(Levering.objects.exists())

    def test_fout_in_een_regel_leest_als_zin_niet_als_dict(self) -> None:
        """Een geneste regel-fout mag de bakker niet als {'hoeveelheid': [...]} bereiken."""
        regels = [{"ingredient_id": self.ingredient.pk, "hoeveelheid": "0"}]

        resp = self._post(self._payload(regels=regels))

        self.assertEqual(resp.status_code, 400)
        self.assertNotIn("{", resp.json()["error"])

    def test_kapotte_json(self) -> None:
        resp = self.client.post(self.url, data="geen json", content_type="application/json")

        self.assertEqual(resp.status_code, 400)

    def test_login_vereist(self) -> None:
        self.client.logout()

        resp = self._post(self._payload())

        self.assertIn(resp.status_code, (302, 403))
        self.assertFalse(Levering.objects.exists())
