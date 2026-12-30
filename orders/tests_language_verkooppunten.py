"""Na de markt, "Wat was er over?", in vier talen (VP01T009, VP01T010; COMMIT_17)."""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings
from django.urls import reverse

from orders.models import InterneRetour, Order, OrderCreatedVia, OrderLine, PickupLocation
from orders.tests_language_hulp import BestellingTaalTestCase
from products.models import Product

SCHERM = {
    "nl": (
        "Wat was er over?",
        "6 mee",
        "Voorstel volgende week niet aanpassen",
        "Naar de bestelling",
        "Derving",
    ),
    "en": (
        "What was left over?",
        "6 taken",
        "Do not adjust next week&#x27;s proposal",
        "To the order",
        "Waste",
    ),
    "de": (
        "Was ist übrig geblieben?",
        "Vorschlag für nächste Woche nicht anpassen",
        "Zur Bestellung",
        "Schwund",
    ),
    "fr": (
        "Qu’est-ce qui reste ?",
        "Ne pas ajuster la proposition de la semaine prochaine",
        "Vers la commande",
        "Perte",
    ),
}
ALLEEN_NL = ("Wat was er over?", "6 mee", "Derving", "Naar de bestelling", "niet aanpassen")


@override_settings(ALLOWED_HOSTS=["*"])
class WatWasErOverTaalTests(BestellingTaalTestCase):
    def maak(self) -> Order:
        punt = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt Teststad", is_eigen_verkooppunt=True
        )
        order = self.maak_bestelling(created_via=OrderCreatedVia.INTERN, pickup_location=punt)
        product = Product.objects.create(name="Testbrood", tenant=self.tenant)
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=6,
            unit_price=Decimal("0.00"),
            total_price=Decimal("0.00"),
        )
        # Opgeslagen, zodat ook de dervingsregel op het scherm staat.
        InterneRetour.objects.create(tenant=self.tenant, order=order, product=product, aantal=2)
        return order

    def test_scherm_per_taal(self) -> None:
        url = reverse("orders:interne_over", args=[self.maak().pk])
        for taal, regels in SCHERM.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)
