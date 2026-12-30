"""Annuleringsmail in de mailtaal (tekstbatch 77T007)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import render_order_cancelled
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order
from payments.models import Payment, Refund


def platte_tekst(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


@override_settings(LANGUAGE_CODE="nl")
class AnnuleringsmailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.save()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            status="cancelled",
            order_date=timezone.now(),
            total=Decimal("1234.50"),
            payment_method="mollie",
            cancellation_reason="Oven <b>kapot</b>",
        )
        payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("1234.50"),
            status="paid",
            mollie_payment_id="tr_annulering_taal",
            paid_at=timezone.now(),
        )
        Refund.objects.create(payment=payment, amount=Decimal("1234.50"), status="pending")

    def render(self, taal: str | None) -> tuple[str, str]:
        if taal is None:
            subject, html = render_order_cancelled(self.tenant.pk, {"order_id": self.order.pk})[:2]
        else:
            with presentatietaal(taal):
                ids = {"order_id": self.order.pk}
                subject, html = render_order_cancelled(self.tenant.pk, ids)[:2]
        return subject, str(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, html = self.render("nl")
        self.assertEqual(subject, "Je bestelling is geannuleerd")
        tekst = platte_tekst(html)
        nummer = self.order.order_number
        for zin in (
            f"Je bestelling bij {self.tenant.name} is geannuleerd",
            "Bestelling geannuleerd",
            "Hoi Anna,",
            f"Je bestelling #{nummer} is helaas geannuleerd.",
            "Reden: Oven &lt;b&gt;kapot&lt;/b&gt;",
            "Het bedrag van &euro; 1234,50 wordt via Mollie naar je rekening teruggestort."
            " Reken op 2 tot 5 werkdagen tot het op je rekening staat.",
            "Naar de webshop",
        ):
            self.assertIn(zin, tekst)

    def test_duits_frans_engels_met_bedrag_per_taal(self) -> None:
        subject, html = self.render("de")
        tekst = platte_tekst(html)
        self.assertEqual(subject, "Deine Bestellung wurde storniert")
        self.assertIn("Bestellung storniert", tekst)
        self.assertIn("Grund: Oven &lt;b&gt;kapot&lt;/b&gt;", tekst)
        self.assertIn("Der Betrag von 1.234,50 € wird über Mollie", tekst)
        self.assertIn("Zum Webshop", tekst)
        self.assertNotIn("geannuleerd", tekst)
        subject, html = self.render("en")
        self.assertIn("The amount of €1,234.50 will be refunded", platte_tekst(html))
        Refund.objects.all().delete()
        Order.objects.filter(pk=self.order.pk).update(refunded_at=timezone.now())
        tekst = platte_tekst(self.render("fr")[1])
        self.assertIn("Le montant vous sera remboursé via Mollie.", tekst)
        self.assertIn("a malheureusement été annulée.", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, html = self.render(None)
        self.assertEqual(subject, "Je bestelling is geannuleerd")
        self.assertIn("Bestelling geannuleerd", platte_tekst(html))
        self.assertNotIn("storniert", html)
