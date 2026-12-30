"""Betaalherinnering en bakherinnering in de mailtaal (tekstbatch 77T013)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications import services
from notifications.context import build_baking_reminder_context
from orders.models import Order


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


@override_settings(MAIL_CONTEXT_EMISSION=True)
class HerinneringenLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.email = "anna@example.com"
        self.customer.save()

    def verstuur(self, soort: str, taal: str) -> tuple[str, str]:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            status="pending",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            language=taal,
        )
        mail.outbox = []
        if soort == "betaal":
            self.assertTrue(services.send_payment_reminder(order, retry_url="https://x.test/b"))
        else:
            self.assertTrue(
                services._send_customer_email(
                    order,
                    "baking_reminder",
                    "emails/baking_reminder.html",
                    build_baking_reminder_context,
                )
            )
        bericht = mail.outbox[0]
        return str(bericht.subject), platte_tekst(bericht.alternatives[0][0])  # type: ignore[union-attr]

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.verstuur("betaal", "nl")
        self.assertEqual(subject, "Herinnering: Je bestelling staat nog open! \U0001f60a")
        for zin in (
            "Rond je betaling af voor het te laat is",
            "Rond je bestelling af!",
            "Hoi Anna,",
            f"Je bestelling bij {self.tenant.name} is nog niet afgerond.",
            "Als je hem niet afrondt, wordt deze bestelling automatisch geannuleerd.",
            "Bestelling afronden",
        ):
            self.assertIn(zin, tekst)
        subject, tekst = self.verstuur("bakken", "nl")
        self.assertEqual(subject, "Vannacht gaan we voor je bakken!")
        self.assertIn("Morgen bakken we je bestelling vers", tekst)
        self.assertIn("Vannacht bakken we speciaal voor jou:", tekst)
        self.assertIn("Bekijk je bestelling", tekst)

    def test_duits_engels_frans(self) -> None:
        subject, tekst = self.verstuur("betaal", "de")
        self.assertEqual(subject, "Erinnerung: Deine Bestellung ist noch offen! \U0001f60a")
        self.assertIn("Wenn du sie nicht abschließt, wird diese Bestellung", tekst)
        self.assertIn("Bestellung abschließen", tekst)
        self.assertIn("Schließ deine Bestellung ab!", tekst)
        self.assertNotIn("Je bestelling", tekst)
        subject, tekst = self.verstuur("bakken", "en")
        self.assertEqual(subject, "Tonight we will be baking for you!")
        self.assertIn("Tonight we are baking especially for you:", tekst)
        self.assertIn("View your order", tekst)
        subject, tekst = self.verstuur("bakken", "fr")
        self.assertEqual(subject, "Cette nuit, nous faisons cuire votre commande !")

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_taal_van_request_lekt_niet_en_naam_blijft_escaped(self) -> None:
        self.tenant.name = "Bakkerij <i>Oost</i>"
        self.tenant.save(update_fields=["name"])
        with translation.override("fr"):
            subject, tekst = self.verstuur("betaal", "fr")
        self.assertEqual(subject, "Herinnering: Je bestelling staat nog open! \U0001f60a")
        self.assertIn("bij Bakkerij &lt;i&gt;Oost&lt;/i&gt; is nog niet afgerond.", tekst)
        with translation.override("de"):
            subject, _tekst = self.verstuur("bakken", "de")
        self.assertEqual(subject, "Vannacht gaan we voor je bakken!")
