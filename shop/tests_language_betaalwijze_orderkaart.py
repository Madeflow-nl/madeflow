"""Betaalwijze op de orderkaart van Mijn bestellingen in vier talen (51T015); NL woordelijk gelijk."""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings
from django.utils import timezone, translation

from orders.models import Order
from shop.tests_language_bestellingen import _BestellingenBasis

VERWACHT = {
    "nl": ("Contant / pin", "Geen betaling nodig"),
    "en": ("Cash / card", "No payment needed"),
    "de": ("Bar / Karte", "Keine Zahlung nötig"),
    "fr": ("Espèces / carte", "Aucun paiement requis"),
}


@override_settings(ALLOWED_HOSTS=["*"])
class BetaalwijzeOrderkaartTalenTests(_BestellingenBasis):
    def setUp(self) -> None:
        super().setUp()
        Order.objects.filter(tenant=self.tenant).update(payment_method="cod")
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            payment_method="",
        )

    def test_betaalwijze_in_de_paginataal(self) -> None:
        for taal, (contant, gratis) in VERWACHT.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                self.assertIn(f'<span class="aoc-payment">{contant}</span>', html)
                self.assertIn(f'<span class="aoc-payment">{gratis}</span>', html)

    def test_backofficelabel_blijft_nl(self) -> None:
        """``payment_method_label`` volgt de backofficetaal (reeks M); NL blijft woordelijk gelijk."""
        order = Order.objects.filter(tenant=self.tenant, payment_method="cod").get()
        with translation.override("nl"):
            self.assertEqual(order.payment_method_label, "Contant / pin")
        with translation.override("fr"):
            self.assertEqual(order.payment_method_label, "Espèces / carte")
            self.assertEqual(order.klant_betaalwijze_label, "Espèces / carte")

    def test_merknaam_en_onbekend_vallen_terug(self) -> None:
        order = Order.objects.filter(tenant=self.tenant, payment_method="cod").get()
        with translation.override("de"):
            order.payment_method = "bitcoin"
            self.assertEqual(order.klant_betaalwijze_label, "Bitcoin")
            order.payment_method = "pin"
            self.assertEqual(order.klant_betaalwijze_label, "Karte")
            order.payment_method = "mollie"
            self.assertEqual(order.klant_betaalwijze_label, "Online-Zahlung")
