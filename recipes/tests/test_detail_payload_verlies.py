"""Verlies-velden in de detail-payload: override vs cascade (koude-blik-follow-up).

De payload draagt alleen de echte recept-override; None = het recept volgt de
bakkerij-standaard (het scherm toont die als placeholder en rekent ermee via
dezelfde cascade als resolve_recipe_loss). Een expliciete 0-override is een
echte override en mag niet naar null pletten.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe


class DetailPayloadVerliesTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)

    def _payload(self, recipe: Recipe) -> dict[str, Any]:
        data: dict[str, Any] = self.client.get(f"/recipes/api/recipes/{recipe.id}/").json()
        return data

    def test_geen_override_blijft_null(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Cascade-brood")
        payload = self._payload(recept)
        self.assertIsNone(payload["production_loss"])
        self.assertIsNone(payload["bake_loss"])

    def test_expliciete_nul_override_plet_niet_naar_null(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Ongebakken",
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        payload = self._payload(recept)
        self.assertEqual(Decimal(payload["production_loss"]), Decimal("0"))
        self.assertEqual(Decimal(payload["bake_loss"]), Decimal("0"))

    def test_gewone_override_komt_door(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant, name="Boterkoek", production_loss=Decimal("2.5")
        )
        payload = self._payload(recept)
        self.assertEqual(Decimal(payload["production_loss"]), Decimal("2.5"))
        self.assertIsNone(payload["bake_loss"])
