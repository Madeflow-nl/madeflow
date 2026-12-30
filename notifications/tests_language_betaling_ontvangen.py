"""Mail "betaling ontvangen" op rekening in de mailtaal (tekstbatch 77T009)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from accounts.services import send_payment_received_on_account
from core.test_base import MadeFlowTestCase
from orders.models import Order


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


@override_settings(MAIL_CONTEXT_EMISSION=True)
class BetalingOntvangenLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna <b>de Vries</b>"
        self.customer.email = "anna@example.com"
        self.customer.save()

    def verstuur(self, taal: str) -> tuple[str, str]:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            status="confirmed",
            order_date=timezone.now(),
            total=Decimal("1234.50"),
            payment_method="on_account",
            language=taal,
        )
        self.nummer = order.order_number
        mail.outbox = []
        self.assertTrue(send_payment_received_on_account(order))
        bericht = mail.outbox[0]
        return str(bericht.subject), platte_tekst(bericht.alternatives[0][0])  # type: ignore[union-attr]

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.verstuur("nl")
        self.assertEqual(subject, f"Betaling ontvangen voor bestelling {self.nummer}")
        for zin in (
            f"Je betaling voor bestelling {self.nummer} is ontvangen",
            "Betaling ontvangen",
            "Bedankt, Anna &lt;b&gt;de Vries&lt;/b&gt;!",
            "We hebben je betaling in goede orde ontvangen.",
            f"Bestelnummer #{self.nummer}",
            "Bedrag &euro;1234,50",
            "Betaaldatum",
        ):
            self.assertIn(zin, tekst)

    def test_duits_engels_frans(self) -> None:
        subject, tekst = self.verstuur("de")
        self.assertEqual(subject, f"Zahlung für Bestellung {self.nummer} erhalten")
        for zin in (
            f"Deine Zahlung für Bestellung {self.nummer} ist eingegangen",
            "Zahlung erhalten",
            "Danke, Anna &lt;b&gt;de Vries&lt;/b&gt;!",
            "Wir haben deine Zahlung erhalten.",
            "Bestellnummer",
            "Betrag 1.234,50 €",
            "Zahlungsdatum",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("Betaling", tekst)
        subject, tekst = self.verstuur("en")
        self.assertEqual(subject, f"Payment received for order {self.nummer}")
        self.assertIn("Amount €1,234.50", tekst)
        subject, tekst = self.verstuur("fr")
        self.assertIn("Nous avons bien reçu votre paiement.", tekst)
        self.assertIn("Date de paiement", tekst)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.verstuur("de")
        self.assertEqual(subject, f"Betaling ontvangen voor bestelling {self.nummer}")
        self.assertIn("We hebben je betaling in goede orde ontvangen.", tekst)
        self.assertNotIn("Zahlung", tekst)
