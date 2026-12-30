"""Het zijpaneel van een bestelling in vier talen (BO04T012 en verder)."""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings
from django.urls import reverse

from orders.models import Order, OrderLine
from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import Product

PANEEL = {
    "nl": (
        "Opmerking klant",
        "Betaling<",
        "Type<",
        ">Locatie<",
        "2 producten",
        "/stuk",
        "Tekst: Gefeliciteerd",
        ">Totaal<",
    ),
    "en": (
        "Customer note",
        "Payment<",
        "Type<",
        ">Location<",
        "2 products",
        "/piece",
        "Text: Gefeliciteerd",
        ">Total<",
    ),
    "de": (
        "Kundenanmerkung",
        "Zahlung<",
        "Typ<",
        ">Standort<",
        "2 Produkte",
        "/Stück",
        "Text: Gefeliciteerd",
        ">Summe<",
    ),
    "fr": (
        "Remarque du client",
        "Paiement<",
        "Type<",
        ">Lieu<",
        "2 produits",
        "/pièce",
        "Texte : Gefeliciteerd",
        ">Total<",
    ),
}
ALLEEN_NL = ("Opmerking klant", "Tekst:", "/stuk", "producten", "Geen datum")


@override_settings(ALLOWED_HOSTS=["*"])
class QuickviewPaneelTests(BestellingTaalTestCase):
    def maak(self) -> Order:
        order = self.maak_bestelling(notes="Graag zacht brood", pickup_date=None)
        product = Product.objects.create(name="Proefbrood", tenant=self.tenant)
        for _ in range(2):
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=1,
                unit_price=Decimal("3.50"),
                custom_text="Gefeliciteerd",
            )
        return order

    def test_paneel_per_taal(self) -> None:
        order = self.maak()
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        for taal, regels in PANEEL.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


ACTIES = {
    "nl": (">Klaar voor afhaal<", ">Pakbon<", ">Factuur aanmaken<", ">Detail openen<"),
    "en": (">Ready for collection<", ">Packing slip<", ">Create invoice<", ">Open details<"),
    "de": (">Bereit zur Abholung<", ">Lieferschein<", ">Rechnung erstellen<", ">Details öffnen<"),
    "fr": (
        ">Prête à être retirée<",
        ">Bon de livraison<",
        ">Créer la facture<",
        ">Ouvrir le détail<",
    ),
}
ACTIES_ALLEEN_NL = ("Klaar voor afhaal", ">Pakbon<", "Factuur aanmaken", "Detail openen")


@override_settings(ALLOWED_HOSTS=["*"])
class QuickviewActieTests(BestellingTaalTestCase):
    def test_actieknoppen_per_taal(self) -> None:
        order = self.maak_bestelling()
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        for taal, regels in ACTIES.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ACTIES_ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
