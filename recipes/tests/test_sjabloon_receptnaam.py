"""De naam van een bestaand recept is op het receptscherm te wijzigen (bakkersproef 10 dec 2026).

De titel was een vaste kop; alleen een verse variant en een nieuw recept hadden een naamveld. Het
veld zet ``recipeName`` en gaat via ``markDirty`` als kop mee bij opslaan (``recept_kop.zet_kop``,
browser-unit ``recipe-getypt.spec.js``: naam, bereiding en voorraad gaan als kop mee).
"""

from __future__ import annotations

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe


class ReceptnaamTests(MadeFlowTestCase):
    def test_bestaand_recept_heeft_een_naamveld(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Naambrood")
        antwoord = self.client.get(reverse("recipes:recipe_detail", args=[recept.pk]))
        self.assertEqual(antwoord.status_code, 200)
        html = antwoord.content.decode()
        veld = html.index('aria-label="Naam van het recept"')
        stuk = html[html.rindex("<input", 0, veld) : html.index(">", veld)]
        self.assertIn('x-model="recipeName"', stuk)
        self.assertIn('value="Naambrood"', stuk)
        self.assertIn('@input="markDirty()"', stuk)
