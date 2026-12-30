"""Een nieuw recept uit de lijst van het scherm: leeg recept + ``sla_getypt_op`` (wortel W2)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe
from recipes.services.recept_aanmaken import maak_uit_lijst
from recipes.services.rekenblad_voorbeeld import voorbeeld_uit_lijst

D = Decimal


class NieuwReceptUitLijstTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="UL-bloem", category="bloem"
        )
        self.lijst: list[dict[str, Any]] = [
            {
                "veld": "nieuwe_regel",
                "sleutel": "nieuw-1",
                "waarde": D(1000),
                "eenheid": "g",
                "ingredient": self.bloem.pk,
            }
        ]

    def test_maak_uit_lijst_met_de_bakker_in_de_audit(self) -> None:
        recept = maak_uit_lijst(self.tenant, self.lijst, {"naam": "UL-brood"}, actor=self.user)
        self.assertEqual((recept.name, recept.batch_g), ("UL-brood", D("1000")))
        opslag = ActivityLog.objects.get(action="recipe_saved", target_id=recept.pk)
        self.assertEqual(opslag.actor, self.user)

    def test_maak_uit_lijst_weigert_zonder_naam_of_zonder_regels(self) -> None:
        for lijst, kop in ((self.lijst, {}), ([], {"naam": "UL-leeg"})):
            with self.subTest(kop=kop), self.assertRaises(ValidationError):
                maak_uit_lijst(self.tenant, lijst, kop)
        self.assertFalse(Recipe.objects.filter(name__startswith="UL-").exists())

    def test_voorbeeld_uit_lijst_bewaart_niets(self) -> None:
        voor = Recipe.objects.count()
        blad = voorbeeld_uit_lijst(self.tenant, self.lijst, {})
        self.assertEqual(blad["batch"], 1000.0)
        self.assertFalse(voorbeeld_uit_lijst(self.tenant, [], {})["batch"])
        self.assertEqual(Recipe.objects.count(), voor)
