"""Foutteksten van het productformulier (API-validatie) in vier talen (BO05T047 en verder).

De bakker ziet de fout in de taal van zijn voorkeur; de Nederlandse tekst blijft de bron.
"""

from __future__ import annotations

import json

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import Product, ProductCategory

BTW = {
    "nl": "Kies een btw-categorie; zonder tarief kan niemand dit bestellen.",
    "en": "Choose a VAT category; without a rate nobody can order this.",
    "de": "Wähle eine MwSt.-Kategorie; ohne Steuersatz kann niemand dies bestellen.",
    "fr": "Choisissez une catégorie de TVA ; sans taux, personne ne peut commander ceci.",
}
WEEKLIMIET = {
    "nl": "Weeklimiet moet minimaal 1 zijn, of leeg.",
    "en": "The weekly limit must be at least 1, or empty.",
    "de": "Das Wochenlimit muss mindestens 1 betragen oder leer sein.",
    "fr": "La limite hebdomadaire doit être d’au moins 1, ou vide.",
}


CATEGORIE = {
    "nl": "Categorie heeft producten en kan niet verwijderd worden.",
    "en": "The category has products and cannot be deleted.",
    "de": "Die Kategorie enthält Produkte und kann nicht gelöscht werden.",
    "fr": "La catégorie contient des produits et ne peut pas être supprimée.",
}
LINK = {
    "nl": "Een link mag geen spaties bevatten.",
    "en": "A link may not contain spaces.",
    "de": "Ein Link darf keine Leerzeichen enthalten.",
    "fr": "Un lien ne peut pas contenir d’espaces.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class ProductValidatieTaalTests(BestellingTaalTestCase):
    def _fouten(self, taal: str, data: dict[str, object]) -> dict[str, list[str]]:
        response = self.client_voor(taal).post(
            "/api/products/manage/", data=json.dumps(data), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400, response.content)
        fouten: dict[str, list[str]] = response.json()
        return fouten

    def test_btw_categorie_per_taal(self) -> None:
        for taal, tekst in BTW.items():
            fouten = self._fouten(taal, {"name": "Desembrood"})
            self.assertEqual(fouten["vat_category"], [tekst], taal)

    def test_veldfouten_per_taal(self) -> None:
        for taal in BTW:
            fouten = self._fouten(taal, {"name": "Desembrood", "weekly_capacity": 0})
            self.assertEqual(fouten["weekly_capacity"], [WEEKLIMIET[taal]], taal)

    def test_link_per_taal(self) -> None:
        for taal in LINK:
            fouten = self._fouten(taal, {"name": "Desembrood", "meer_info_url": "/een pagina"})
            self.assertEqual(fouten["meer_info_url"], [LINK[taal]], taal)

    def test_categorie_met_producten_per_taal(self) -> None:
        categorie = ProductCategory.objects.create(tenant=self.tenant, name="Brood", slug="brood")
        product = Product.objects.create(name="Desembrood", tenant=self.tenant)
        product.categories.add(categorie)
        for taal, tekst in CATEGORIE.items():
            response = self.client_voor(taal).delete(
                reverse("products:category-delete", args=[categorie.pk])
            )
            self.assertEqual(response.status_code, 409, taal)
            self.assertEqual(response.json()["error"], tekst, taal)
