"""De productiematrix in vier talen (BO03T004 en verder)."""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest import mock

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from production.models import StockProduction
from production.tests_language_hulp import ProductieTaalTestCase
from products.models import Product, ProductCategory

VERWACHT = {
    "nl": ("Productiematrix</h1>", "Deze week</button>", "Persoonlijke tekst opdrachten"),
    "en": (
        "Production matrix</h1>",
        "This week</button>",
        "Custom text orders",
        ">Tomorrow<",
        ">Production list<",
    ),
    "de": ("Produktionsmatrix</h1>", "Diese Woche</button>", "persönlichem Text", ">bis<"),
    "fr": (
        "Matrice de production</h1>",
        "Cette semaine</button>",
        "texte personnalisé",
        ">au<",
        ">Liste de production<",
    ),
}
ALLEEN_NL = (
    "Productiematrix",
    "Deze week",
    "Vorige periode",
    "Persoonlijke tekst",
    "t/m",
)
TEKST = [{"date": date(2026, 11, 20), "lines": []}]


def maak_data(test: ProductieTaalTestCase) -> None:
    categorie = ProductCategory.objects.create(tenant=test.tenant, name="Brood", slug="b")
    brood = Product.objects.create(
        tenant=test.tenant,
        name="Proefbrood",
        sku="PB",
        vat_category=test.vat_laag,
        weight_grams=30,
        is_active=True,
    )
    brood.categories.set([categorie])
    StockProduction.objects.create(
        tenant=test.tenant, product=brood, production_date=timezone.localdate(), quantity=4
    )


@override_settings(ALLOWED_HOSTS=["*"])
class MatrixTaalTests(ProductieTaalTestCase):
    def test_matrix_per_taal(self) -> None:
        maak_data(self)
        for taal, regels in VERWACHT.items():
            with mock.patch("production.views.load_matrix_custom_texts", return_value=TEKST):
                html = self.pagina(taal, reverse("production:matrix"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


STOCK = {
    "nl": ("Huidige voorraad", "Vorige dag", "was 5", "Voorraad corrigeren"),
    "en": ("Current stock", "Previous day", "was 5", "Correct stock"),
    "de": ("Aktueller Bestand", "Nächster Tag", "war 5", "Bestand korrigieren"),
    "fr": ("Stock actuel", "Jour suivant", "était 5", "Corriger le stock"),
}
LEEG = {
    "nl": "Geen productiegegevens",
    "en": "No production data",
    "de": "Keine Produktionsdaten",
    "fr": "Aucune donnée de production",
}


@override_settings(ALLOWED_HOSTS=["*"])
class MatrixTabelTaalTests(ProductieTaalTestCase):
    def test_leeg_per_taal(self) -> None:
        for taal, tekst in LEEG.items():
            with self.subTest(taal=taal):
                self.assertIn(tekst, self.pagina(taal, reverse("production:matrix")))

    def test_voorraad_per_taal(self) -> None:
        maak_data(self)

        def verrijk(ctx: Any, *_: Any) -> tuple[bool, dict[int, int]]:
            for cat in ctx.categories:
                for product in cat.products:
                    product.voorraad_stand = 5
                    product.projectie_cells = []
                    product.week_tekort = True
            return True, {}

        for taal, regels in STOCK.items():
            with mock.patch("production.views._verrijk_met_voorraad", side_effect=verrijk):
                html = self.pagina(taal, reverse("production:matrix"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)


QUICKVIEW = {
    "nl": ("Besteld + winkel = totaal", "Bestellers laden...", ">Totaal<", ">Webshop nog<"),
    "en": ("Ordered + shop = total", "Loading customers...", ">Total<", ">Webshop left<"),
    "de": ("Bestellt + Laden = Summe", "Besteller werden geladen", ">Summe<", ">Webshop noch<"),
    "fr": ("Commandé + boutique = total", "Chargement des clients", ">Total<", ">Reste en ligne<"),
}
KOPIEER = {
    "en": (
        "Choose a day from the last two weeks",
        "%(aantal)s products",
        "%(aantal)s product'",
        ">Copy<",
        "stays the same",
    ),
    "de": ("Wähle einen Tag aus den letzten zwei Wochen", ">Kopieren<", "bleibt gleich"),
    "fr": (
        "Choisissez un jour parmi les deux",
        "%(aantal)s produits",
        "%(aantal)s produit'",
        ">Copier<",
        "reste identique",
    ),
}
KOPIEER_NL = ("Kies een dag uit", ">Kopiëren<", "blijft gelijk", "Dag om van te kopiëren")
QUICKVIEW_NL = ("Besteld + winkel", "Bestellers laden", ">Webshop nog<", "Nog niets besteld")


@override_settings(ALLOWED_HOSTS=["*"])
class QuickviewTaalTests(ProductieTaalTestCase):
    def test_quickview_per_taal(self) -> None:
        maak_data(self)
        for taal, regels in QUICKVIEW.items():
            html = self.pagina(taal, reverse("production:matrix"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            for regel in KOPIEER.get(taal, ()):
                with self.subTest(taal=taal, kopieer=regel):
                    self.assertIn(regel, html)
            for tekst in QUICKVIEW_NL + KOPIEER_NL if taal != "nl" else ():
                with self.subTest(taal=taal, nl=tekst):
                    self.assertNotIn(tekst, html)
