"""Statuslabels en keuzelijsten van de bestelschermen in vier talen (BO04T022)."""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse
from django.utils import translation

from orders.models import Order
from orders.tests_language_hulp import BestellingTaalTestCase

FILTER = {
    "nl": ("Wacht op betaling", "In behandeling", "Klaar voor afhaal", "Afgerond", "Geannuleerd"),
    "en": ("Awaiting payment", "Processing", "Ready for collection", "Completed", "Cancelled"),
    "de": ("In Bearbeitung", "Bereit zur Abholung", "Abgeschlossen"),
    "fr": ("En cours de traitement", "Prête à être retirée", "Terminée"),
}
ALLEEN_NL = ("In behandeling", "Klaar voor afhaal", "Afgerond", "Geannuleerd")
QUICKVIEW = {
    "nl": ("Pickup", "Contant / pin"),
    "en": ("Collection", "Cash / card"),
    "de": ("Abholung", "Bar / Karte"),
    "fr": ("Retrait", "Espèces / carte"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class LabelTaalTests(BestellingTaalTestCase):
    def test_statusfilter_per_taal(self) -> None:
        for taal, regels in FILTER.items():
            html = self.pagina(taal, reverse("orders:list"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(f"<span>{regel}</span>", html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(f"<span>{tekst}</span>", html)

    def test_type_en_betaalwijze_in_zijpaneel(self) -> None:
        order = self.maak_bestelling(payment_method="cod")
        url = reverse("orders:order_quickview", kwargs={"pk": order.pk})
        for taal, regels in QUICKVIEW.items():
            html = self.pagina(taal, url)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(f">{regel}<", html)

    def test_opgeslagen_waarde_blijft_gelijk(self) -> None:
        with translation.override("de"):
            labels = {waarde: str(label) for waarde, label in Order.STATUS_CHOICES}
        self.assertEqual(labels["processing"], "In Bearbeitung")
        self.assertEqual(set(labels), {w for w, _ in Order.STATUS_CHOICES})
