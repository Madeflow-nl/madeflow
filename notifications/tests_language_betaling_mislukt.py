"""Mails "betaling mislukt" en checkoutherinnering in de mailtaal (tekstbatch 77T012)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications import services
from notifications.email_queue._renderers import render_payment_failed
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


@override_settings(MAIL_CONTEXT_EMISSION=True)
class BetalingMisluktLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna <b>de Vries</b>"
        self.customer.email = "anna@example.com"
        self.customer.save()

    def bestelling(self, taal: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            status="pending",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            language=taal,
        )

    def verstuur(self, soort: str, taal: str) -> tuple[str, str]:
        order = self.bestelling(taal)
        mail.outbox = []
        verzender = {
            "mislukt": services.send_payment_failed,
            "checkout": services.send_checkout_reminder,
        }[soort]
        self.assertTrue(verzender(order, retry_url="https://x.test/betaal"))
        bericht = mail.outbox[0]
        return str(bericht.subject), platte_tekst(bericht.alternatives[0][0])  # type: ignore[union-attr]

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.verstuur("mislukt", "nl")
        self.assertEqual(subject, "Je betaling is niet gelukt \U0001f615")
        for zin in (
            "Je bestelling is bewaard - probeer het opnieuw",
            "De betaling is helaas niet gelukt!",
            "Hoi Anna,",
            f"De betaling voor je bestelling bij {self.tenant.name} is helaas niet gelukt.",
            "Je bestelling is wel voor je bewaard. Probeer het direct opnieuw via onderstaande"
            " knop.",
            "Opnieuw betalen",
        ):
            self.assertIn(zin, tekst)
        subject, tekst = self.verstuur("checkout", "nl")
        self.assertEqual(subject, "Je bestelling staat nog open!")
        for zin in (
            "Je was er bijna!",
            "Je bestelling staat nog open. Rond je bestelling af, dan gaan wij direct voor je"
            " aan de slag!",
            "Bestelling afronden",
        ):
            self.assertIn(zin, tekst)

    def test_duits_engels_frans_op_directe_route_en_queue(self) -> None:
        subject, tekst = self.verstuur("mislukt", "de")
        self.assertEqual(subject, "Deine Zahlung hat nicht geklappt \U0001f615")
        for zin in (
            "Deine Bestellung ist gespeichert - versuch es noch einmal",
            "Die Zahlung hat leider nicht geklappt!",
            "Hallo Anna,",
            "Erneut bezahlen",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("Je bestelling", tekst)
        subject, tekst = self.verstuur("checkout", "en")
        self.assertEqual(subject, "Your order is still open!")
        self.assertIn("You were almost there!", tekst)
        self.assertIn("Complete your order", tekst)
        subject, tekst = self.verstuur("checkout", "fr")
        self.assertIn("Terminer la commande", tekst)
        order = self.bestelling("fr")
        with presentatietaal("fr"):
            subject, html, _plain, _van = render_payment_failed(
                self.tenant.pk, {"order_id": order.pk}
            )
        self.assertEqual(subject, "Votre paiement n'a pas abouti \U0001f615")
        self.assertIn("Payer à nouveau", platte_tekst(html))

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_taal_van_request_lekt_niet_en_naam_blijft_escaped(self) -> None:
        self.tenant.name = "Bakkerij <i>Oost</i>"
        self.tenant.save(update_fields=["name"])
        with translation.override("de"):
            subject, tekst = self.verstuur("mislukt", "de")
        self.assertEqual(subject, "Je betaling is niet gelukt \U0001f615")
        self.assertIn("bij Bakkerij &lt;i&gt;Oost&lt;/i&gt; is helaas niet gelukt.", tekst)
        self.assertNotIn("Zahlung", tekst)
