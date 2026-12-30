"""Tests voor de tel-actie-endpoint 'Voorraad invoeren' (sourcing C8b-2)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from recipes.models import Ingredient
from sourcing.models import Voorraadtelling


class VoorraadTellingInvoerenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ingredient = Ingredient.objects.create(
            tenant=self.tenant, name="Bio Bloem", is_organic=True
        )
        self.url = reverse("sourcing:voorraad_telling_invoeren")

    def test_records_telling_in_grammen(self) -> None:
        resp = self.client.post(
            self.url,
            data=json.dumps(
                {"ingredient_id": self.ingredient.id, "hoeveelheid": "25", "eenheid": "kg"}
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        telling = Voorraadtelling.objects.get(tenant=self.tenant, ingredient=self.ingredient)
        self.assertEqual(telling.getelde_hoeveelheid, Decimal("25000"))

    def test_records_expliciete_teldatum(self) -> None:
        resp = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "ingredient_id": self.ingredient.id,
                    "hoeveelheid": "25",
                    "eenheid": "kg",
                    "teldatum": "2026-05-01",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        telling = Voorraadtelling.objects.get(tenant=self.tenant, ingredient=self.ingredient)
        self.assertEqual(telling.teldatum, date(2026, 5, 1))

    def test_rejects_niet_massa_eenheid(self) -> None:
        resp = self.client.post(
            self.url,
            data=json.dumps(
                {"ingredient_id": self.ingredient.id, "hoeveelheid": "10", "eenheid": "stuks"}
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Voorraadtelling.objects.count(), 0)

    def test_rejects_toekomstige_teldatum(self) -> None:
        resp = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "ingredient_id": self.ingredient.id,
                    "hoeveelheid": "10",
                    "eenheid": "kg",
                    "teldatum": "2999-01-01",
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Voorraadtelling.objects.count(), 0)

    def test_rejects_unknown_ingredient(self) -> None:
        resp = self.client.post(
            self.url,
            data=json.dumps({"ingredient_id": 999999, "hoeveelheid": "25", "eenheid": "kg"}),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Voorraadtelling.objects.count(), 0)

    def test_rejects_invalid_json(self) -> None:
        resp = self.client.post(self.url, data="niet json", content_type="application/json")

        self.assertEqual(resp.status_code, 400)


class VoorraadTellingenBulkInvoerenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Bio Bloem", is_organic=True
        )
        self.spelt = Ingredient.objects.create(
            tenant=self.tenant, name="Bio Spelt", is_organic=True
        )
        self.other_bloem = Ingredient.objects.create(
            tenant=self.other_tenant, name="Andere Bio Bloem", is_organic=True
        )
        self.url = reverse("sourcing:voorraad_tellingen_bulk_invoeren")

    def _post(self, payload: dict[str, object]) -> Any:
        return self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
        )

    def test_records_meerdere_tellingen_met_dezelfde_teldatum(self) -> None:
        resp = self._post(
            {
                "teldatum": "2026-05-01",
                "regels": [
                    {"ingredient_id": self.bloem.id, "hoeveelheid": "25", "eenheid": "kg"},
                    {
                        "ingredient_id": self.spelt.id,
                        "hoeveelheid": "1500",
                        "eenheid": "g",
                        "reden": "beginbalans",
                    },
                ],
            }
        )

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["count"], 2)
        tellingen = Voorraadtelling.objects.filter(tenant=self.tenant).order_by("ingredient__name")
        self.assertEqual([telling.teldatum for telling in tellingen], [date(2026, 5, 1)] * 2)
        self.assertEqual(
            [telling.getelde_hoeveelheid for telling in tellingen],
            [Decimal("25000"), Decimal("1500")],
        )

    def test_rejects_lege_regels(self) -> None:
        resp = self._post({"teldatum": "2026-05-01", "regels": []})

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Voorraadtelling.objects.count(), 0)

    def test_rejects_other_tenant_ingredient_zonder_partial_save(self) -> None:
        resp = self._post(
            {
                "teldatum": "2026-05-01",
                "regels": [
                    {"ingredient_id": self.bloem.id, "hoeveelheid": "25", "eenheid": "kg"},
                    {"ingredient_id": self.other_bloem.id, "hoeveelheid": "25", "eenheid": "kg"},
                ],
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["error"], "Onbekend ingredient.")
        self.assertEqual(Voorraadtelling.objects.count(), 0)

    def test_rejects_toekomstige_teldatum(self) -> None:
        resp = self._post(
            {
                "teldatum": "2999-01-01",
                "regels": [{"ingredient_id": self.bloem.id, "hoeveelheid": "25", "eenheid": "kg"}],
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Voorraadtelling.objects.count(), 0)

    def test_rejects_niet_massa_eenheid_zonder_partial_save(self) -> None:
        resp = self._post(
            {
                "teldatum": "2026-05-01",
                "regels": [
                    {"ingredient_id": self.bloem.id, "hoeveelheid": "25", "eenheid": "kg"},
                    {"ingredient_id": self.spelt.id, "hoeveelheid": "10", "eenheid": "stuks"},
                ],
            }
        )

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Voorraadtelling.objects.count(), 0)
