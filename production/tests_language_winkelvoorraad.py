"""Het scherm Winkelvoorraad nu in vier talen (BO03T001, BO03T002)."""

from __future__ import annotations

from typing import Any

from django.test import override_settings
from django.urls import reverse

from core.test_base import WinkelvoorraadAanMixin
from production.tests_language_hulp import ProductieTaalTestCase
from products.models import Product

VERWACHT = {
    "nl": ("Winkelvoorraad nu</h1>", "<span>Ligt</span>", "Deeg ligt vast"),
    "en": ("Shop stock now</h1>", "<span>On the shelf</span>", "<span>Ord.</span>"),
    "de": ("Ladenbestand aktuell</h1>", "<span>Im Laden</span>", "Teig fest"),
    "fr": ("Stock du magasin en ce", "<span>En rayon</span>"),
}
ALLEEN_NL = (
    "Winkelvoorraad nu",
    "<span>Vrij</span>",
    "Hoeveel liggen er echt?",
    "Deeg ligt vast",
    "Voor vandaag staat er niets",
    "Gereserveerd:",
    ">Opslaan<",
    "bodem %(aantal)s",
)


@override_settings(ALLOWED_HOSTS=["*"])
class WinkelvoorraadTaalTests(WinkelvoorraadAanMixin, ProductieTaalTestCase):
    def test_scherm_per_taal(self) -> None:
        for taal, regels in VERWACHT.items():
            html = self.pagina(taal, reverse("production:winkelvoorraad"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


FOUTEN = {
    "nl": (
        "Ongeldige invoer.",
        "Kies een product van deze bakkerij.",
        "Een telling kan niet onder nul liggen.",
    ),
    "en": ("Invalid input.", "Choose a product from this bakery.", "A count cannot be below zero."),
    "de": (
        "Ungültige Eingabe.",
        "Wähle ein Produkt dieser Bäckerei.",
        "Eine Zählung kann nicht unter null liegen.",
    ),
    "fr": (
        "Saisie invalide.",
        "Choisissez un produit de cette boulangerie.",
        "Un comptage ne peut pas être inférieur à zéro.",
    ),
}
DIENSTFOUT = {
    "nl": "Dit brood staat vandaag niet op de baklijst.",
    "en": "This bread is not on today’s bake list.",
    "de": "Dieses Brot steht heute nicht auf der Backliste.",
    "fr": "Ce pain ne figure pas sur la liste de cuisson d’aujourd’hui.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class WinkelvoorraadFoutenTaalTests(WinkelvoorraadAanMixin, ProductieTaalTestCase):
    def _post(self, taal: str, product: int, geteld: int) -> dict[str, Any]:
        response = self.client_voor(taal).post(
            reverse("production:winkelvoorraad_correctie"),
            {"product": product, "geteld": geteld},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        return dict(response.json())

    def test_formulierfouten_per_taal(self) -> None:
        for taal, (algemeen, product, nul) in FOUTEN.items():
            fout = self._post(taal, 0, -1)
            with self.subTest(taal=taal):
                self.assertEqual(fout["error"], algemeen)
                self.assertEqual(fout["errors"]["product"], [product])
                self.assertEqual(fout["errors"]["geteld"], [nul])

    def test_dienstfout_per_taal(self) -> None:
        brood = Product.objects.create(
            tenant=self.tenant,
            name="Proefbrood",
            sku="SKU-PB",
            vat_category=self.vat_laag,
            weight_grams=30,
            is_active=True,
        )
        for taal, tekst in DIENSTFOUT.items():
            with self.subTest(taal=taal):
                self.assertEqual(self._post(taal, brood.pk, 3)["error"], tekst)
