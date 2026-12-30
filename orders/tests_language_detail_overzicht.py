"""Infokaart en betaalkaart van het tabblad Overzicht in vier talen (BO04T032 e.v.)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

INFOKAART = {
    "nl": (
        "Bestel-meta",
        "Besteldatum",
        "Laatst gewijzigd",
        "Zakelijk",
        "14 dagen",
        "Bekijk klant →",
    ),
    "en": (
        "Order details",
        "Order date",
        "Last modified",
        "Business",
        "14 days",
        "View customer →",
    ),
    "de": (
        "Bestelldetails",
        "Bestelldatum",
        "Zuletzt geändert",
        "Geschäftlich",
        "14 Tage",
        "Kunde ansehen →",
    ),
    "fr": (
        "Détails de la commande",
        "Date de commande",
        "Dernière modification",
        "Professionnel",
        "14 jours",
        "Voir le client →",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InfokaartTaalTests(BestellingTaalTestCase):
    def test_infokaart_per_taal(self) -> None:
        order = self.maak_bestelling(
            order_number="2001", billing_company="Firma Proef", payment_term_days=14
        )
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in INFOKAART.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                with self.subTest(taal=taal, nl=True):
                    self.assertNotIn("Bestel-meta", html)
                    self.assertNotIn("Laatst gewijzigd", html)

    def test_levering_wijze_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2002", fulfilment_type="delivery")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        verwacht = {"nl": "Bezorgen", "en": "Delivery", "de": "Lieferung", "fr": "Livraison"}
        for taal, tekst in verwacht.items():
            html = self.pagina(taal, url)
            with self.subTest(taal=taal):
                self.assertIn(f"<strong> {tekst} </strong>", html)


BETAALKAART = {
    "nl": (
        "Subtotaal producten",
        "Totaal (incl. BTW)",
        "Opmerkingen",
        "/ 5000 tekens",
        "Bestelregels",
    ),
    "en": (
        "Subtotal products",
        "Total (incl. VAT)",
        "Comments",
        "/ 5000 characters",
        "Order lines",
    ),
    "de": (
        "Zwischensumme Produkte",
        "Gesamt (inkl. MwSt.)",
        "Anmerkungen",
        "/ 5000 Zeichen",
        "Bestellpositionen",
    ),
    "fr": (
        "Sous-total produits",
        "Total (TVA comprise)",
        "Remarques",
        "/ 5000 caractères",
        "Lignes de commande",
    ),
}
# Het bedrag (met euroteken en minteken) komt uit het script via BoBedrag.bedrag (NL-23f).
REGELS_ALPINE = {
    "nl": (
        "Totaal %(bedrag)s",
        "Geen orderregels in deze bestelling.",
        "Actiekorting %(bedrag)s (in het regeltotaal)",
    ),
    "en": (
        "Total %(bedrag)s",
        "No order lines in this order.",
        "Promo discount %(bedrag)s (included in the line total)",
    ),
    "de": (
        "Gesamt %(bedrag)s",
        "Keine Bestellpositionen in dieser Bestellung.",
        "Aktionsrabatt %(bedrag)s (im Zeilenbetrag enthalten)",
    ),
    "fr": (
        "Total %(bedrag)s",
        "Aucune ligne dans cette commande.",
        "Réduction promo %(bedrag)s (comprise dans le total de la ligne)",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BetaalkaartEnRegelsTaalTests(BestellingTaalTestCase):
    def test_betaalkaart_opmerkingen_en_regels_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2003")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in BETAALKAART.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)

    def test_alpine_teksten_van_de_regels_per_taal(self) -> None:
        order = self.maak_bestelling(order_number="2004")
        url = reverse("orders:detail", kwargs={"order_id": order.pk})
        for taal, regels in REGELS_ALPINE.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                self.assertNotIn("Geen orderregels in deze bestelling.", html)
