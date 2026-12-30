"""Bedragen in klantmails in de notatie van de mailtaal (tekstbatch 77T005)."""

from __future__ import annotations

import html as html_lib
import re
from datetime import date
from decimal import Decimal

from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import (
    render_order_confirmation,
    render_order_payment_request,
)
from notifications.email_queue.render_language import presentatietaal
from notifications.templatetags.mail_taal import mail_bedrag, mailbedrag
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


def platte_tekst(html: str) -> str:
    # Alleen gewone witruimte samenvoegen; harde spaties horen bij de notatie.
    tekst = html_lib.unescape(re.sub(r"<[^>]+>", " ", html))
    return re.sub(r"[ \t\r\n]+", " ", tekst).strip()


class MailBedragTests(MadeFlowTestCase):
    def test_notatie_per_taal(self) -> None:
        verwacht = {
            "nl": ("€12,50", "&euro;&nbsp;12,50"),
            "en": ("€12.50", "€12.50"),
            "de": ("12,50 €", "12,50 €"),
            "fr": ("12,50 €", "12,50 €"),
        }
        for taal, (kaal, spatie) in verwacht.items():
            getal = "12.50" if taal == "en" else "12,50"
            with self.subTest(taal=taal), presentatietaal(taal):
                self.assertEqual(mailbedrag(getal), kaal)
                self.assertEqual(mailbedrag(getal, "spatie"), spatie)
        with presentatietaal("nl"):
            self.assertEqual(mail_bedrag("12,50", "€ "), "€ 12,50")
            self.assertEqual(mailbedrag("1234,50"), "€1234,50")
        with presentatietaal("de"):
            self.assertEqual(mailbedrag("1234,50"), "1.234,50\u00a0€")
        with presentatietaal("fr"):
            self.assertEqual(mailbedrag("-1234,50"), "-1\u00a0234,50\u00a0€")
        with presentatietaal("en"):
            self.assertEqual(mailbedrag("1234.50"), "€1,234.50")

    def test_waarde_wordt_ge_escaped(self) -> None:
        with presentatietaal("de"):
            self.assertEqual(mailbedrag("<b>1</b>"), "&lt;b&gt;1&lt;/b&gt;\u00a0€")

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            self.assertEqual(mailbedrag("12,50"), "€12,50")


class MailBedragInMailTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(
            tenant=self.tenant, name="Desem", is_active=True, vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 6, 8),
            pickup_location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
            payment_method="mollie",
            payment_link_url="https://betaal.example/x",
        )
        OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("6.25"),
            total_price=Decimal("12.50"),
        )

    def render(self, taal: str, betaalverzoek: bool = False) -> tuple[str, str]:
        renderer = render_order_payment_request if betaalverzoek else render_order_confirmation
        with presentatietaal(taal):
            subject, html, _plain, _from = renderer(self.tenant.pk, {"order_id": self.order.pk})
        return str(subject), platte_tekst(str(html))

    def test_nl_ongewijzigd(self) -> None:
        _s, tekst = self.render("nl")
        self.assertIn("2 x € 6,25", tekst)
        self.assertIn("Totaal €12,50", tekst)
        subject, tekst = self.render("nl", betaalverzoek=True)
        self.assertEqual(subject, f"Betaalverzoek voor je bestelling {self.order.order_number}")
        self.assertIn("Betaal nu € 12,50", tekst)

    def test_duits_engels_frans(self) -> None:
        _s, tekst = self.render("de")
        self.assertIn("2 x 6,25 €", tekst)
        self.assertIn("Summe 12,50 €", tekst)
        self.assertNotIn("€12,50", tekst)
        subject, tekst = self.render("en", betaalverzoek=True)
        self.assertEqual(subject, f"Payment request for your order {self.order.order_number}")
        self.assertIn("Pay now €12.50", tekst)
        self.assertIn("Total €12.50", tekst)
        _s, tekst = self.render("fr", betaalverzoek=True)
        self.assertIn("Payer maintenant 12,50 €", tekst)
