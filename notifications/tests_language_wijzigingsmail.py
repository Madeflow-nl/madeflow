"""Wijzigingsmail ("bestelling aangepast") in de mailtaal, queue en directe route (77T010)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import render_order_modified
from notifications.email_queue.render_language import presentatietaal
from notifications.services import send_order_modified
from orders.models import Order


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


@override_settings(MAIL_CONTEXT_EMISSION=True)
class WijzigingsmailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna<b> de Vries"
        self.customer.email = "anna@example.com"
        self.customer.save()

    def order(self, taal: str) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            status="confirmed",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            payment_method="mollie",
            language=taal,
        )
        self.nummer = order.order_number
        return order

    def queue(self, taal: str) -> tuple[str, str]:
        order = self.order(taal)
        with presentatietaal(taal):
            subject, html = render_order_modified(self.tenant.pk, {"order_id": order.pk})[:2]
        return str(subject), platte_tekst(html)

    def direct(self, taal: str) -> tuple[str, str]:
        mail.outbox = []
        self.assertTrue(send_order_modified(self.order(taal)))
        bericht = mail.outbox[0]
        return str(bericht.subject), platte_tekst(bericht.alternatives[0][0])  # type: ignore[union-attr]

    def test_nl_woordelijk_gelijk_op_beide_routes(self) -> None:
        subject, tekst = self.queue("nl")
        nummers = [self.nummer]
        self.assertEqual(subject, "Je wijziging is verwerkt, Anna<b>!")
        subject_direct, tekst_direct = self.direct("nl")
        nummers.append(self.nummer)
        self.assertEqual(subject_direct, "Je bestelling is aangepast")
        for inhoud, nummer in zip((tekst, tekst_direct), nummers, strict=True):
            for zin in (
                f"Je wijziging op bestelling {nummer} is verwerkt.",
                "Wijziging verwerkt",
                "We hebben je wijziging verwerkt. Hier is je bijgewerkte bestelling:",
                "Wijzig je bestelling",
            ):
                self.assertIn(zin, inhoud)
            self.assertIn("Hoi Anna&lt;b&gt;,", inhoud)

    def test_duits_frans_engels(self) -> None:
        subject, tekst = self.queue("de")
        self.assertEqual(subject, "Deine Änderung ist verarbeitet, Anna<b>!")
        for zin in (
            f"Deine Änderung an Bestellung {self.nummer} ist verarbeitet.",
            "Änderung verarbeitet",
            "Hallo Anna&lt;b&gt;,",
            "Wir haben deine Änderung verarbeitet. Hier ist deine aktualisierte Bestellung:",
            "Bestellung ändern",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("wijziging", tekst)
        subject, tekst = self.direct("fr")
        self.assertEqual(subject, "Votre commande a été modifiée")
        self.assertIn("Nous avons pris en compte votre modification.", tekst)
        subject, tekst = self.direct("en")
        self.assertEqual(subject, "Your order has been updated")
        self.assertIn("Change processed", tekst)

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.direct("de")
            subject_q = str(
                render_order_modified(self.tenant.pk, {"order_id": self.order("de").pk})[0]
            )
        self.assertEqual(subject, "Je bestelling is aangepast")
        self.assertEqual(subject_q, "Je wijziging is verwerkt, Anna<b>!")
        self.assertIn("Wijziging verwerkt", tekst)
        self.assertNotIn("Änderung", tekst)
