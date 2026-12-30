"""Een onbevestigd ingrediënt staat nooit als "Vrij" of "Allergeenvrij" in beeld (klikproef 9 dec 2026,
ronde 2): de lijst en het QuickView-paneel tonen dan "Nog bevestigen"."""

from __future__ import annotations

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient


class OnbevestigdNietVrijTests(MadeFlowTestCase):
    def test_lijst_toont_vrij_alleen_bevestigd_en_anders_nog_bevestigen(self) -> None:
        antwoord = self.client.get(reverse("recipes:ingredient_list"))
        self.assertEqual(antwoord.status_code, 200)
        html = antwoord.content.decode()
        self.assertIn("ing.allergen_free && !ing.allergens_unconfirmed", html)
        self.assertIn('x-show="ing.allergens_unconfirmed"', html)
        self.assertIn("Nog bevestigen", html)
        self.assertIn("qvData.allergen_free && !qvData.allergenen_onbevestigd", html)

    def test_detail_api_geeft_onbevestigd_mee(self) -> None:
        ing = Ingredient.objects.create(
            tenant=self.tenant,
            name="Couverture puur",
            allergen_free=True,
            allergenen_onbevestigd=True,
        )
        antwoord = self.client.get(f"/recipes/api/ingredients/{ing.pk}/detail/")
        self.assertEqual(antwoord.status_code, 200)
        self.assertTrue(antwoord.json()["allergenen_onbevestigd"])
