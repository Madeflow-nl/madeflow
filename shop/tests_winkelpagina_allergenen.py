"""De webshop toont altijd een aparte allergenenlijst onder de ingrediëntendeclaratie (besluit
De productowner 10 dec 2026, "1a"; bakkersproef f87a5ff34, rood: een eigen tekst zonder sesam liet de klant
sesam nergens zien)."""

from __future__ import annotations

import re

from django.core.cache import cache

from shop.tests_winkelpagina import HOST, WinkelpaginaBasis


class AllergenenOnderDeDeclaratieTests(WinkelpaginaBasis):
    def html(self) -> str:
        cache.clear()
        response = self.client.get(self.url, HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        return re.sub(
            r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", " ".join(response.content.decode().split()))
        )

    def test_eigen_tekst_zonder_sesam_toont_sesam_eronder(self) -> None:
        self.lennox.ingredients_text = "Bio TARWEBLOEM, verse MELK van de boer"
        self.lennox.allergens = ["gluten", "milk", "sesame"]
        self.lennox.save()
        html = self.html()
        self.assertIn("<dt>Ingrediënten</dt><dd>Bio TARWEBLOEM, verse MELK van de boer</dd>", html)
        self.assertIn("<dt>Allergenen</dt><dd>Gluten, Melk, Sesam</dd>", html)

    def test_alleen_allergenen_zonder_tekst(self) -> None:
        self.lennox.ingredients_text = ""
        self.lennox.allergens = ["sesame"]
        self.lennox.save()
        self.assertIn("<dt>Allergenen</dt><dd>Sesam</dd>", self.html())

    def test_zonder_allergenen_geen_lijst(self) -> None:
        self.lennox.ingredients_text = "Tarwe"
        self.lennox.allergens = []
        self.lennox.save()
        self.assertNotIn("<dt>Allergenen</dt>", self.html())
