"""Categorie van een recept wijzigen (POST /recipes/api/recipes/<id>/category/).

Sinds de oranje ronde (10 dec 2026, 12) kiest de bakker de categorie ook op het receptscherm. Het
antwoord geeft de nieuwe ``updated_at`` van het recept mee: het scherm stuurt die bij de volgende
opslag als ``loaded_updated_at``, anders zou die opslag als verouderd geweigerd worden.
"""

from __future__ import annotations

import json

from django.urls import reverse

from core.test_base import TwoTenantTestCase
from recipes.models import Recipe, RecipeCategory


class ReceptCategorieTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(tenant=self.tenant, name="RC-brood")
        self.brood = RecipeCategory.objects.create(tenant=self.tenant, name="RC-Brood")
        self.vreemd = RecipeCategory.objects.create(tenant=self.other_tenant, name="RC-Vreemd")

    def _post(self, category_id: int | None) -> object:
        return self.client.post(
            reverse("recipes:api_recipe_change_category", args=[self.recept.pk]),
            json.dumps({"category_id": category_id}),
            content_type="application/json",
        )

    def test_kiezen_geeft_de_nieuwe_opslagtijd_mee(self) -> None:
        r = self._post(self.brood.pk)
        self.assertEqual(r.status_code, 200, r.content)  # type: ignore[attr-defined]
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.category_id, self.brood.pk)
        data = r.json()  # type: ignore[attr-defined]
        self.assertEqual(data["category_name"], "RC-Brood")
        self.assertEqual(data["updated_at"], self.recept.updated_at.isoformat())

    def test_geen_categorie_en_categorie_van_een_andere_bakkerij(self) -> None:
        self._post(self.brood.pk)
        self.assertEqual(self._post(None).status_code, 200)  # type: ignore[attr-defined]
        self.recept.refresh_from_db()
        self.assertIsNone(self.recept.category_id)
        self.assertEqual(self._post(self.vreemd.pk).status_code, 404)  # type: ignore[attr-defined]
