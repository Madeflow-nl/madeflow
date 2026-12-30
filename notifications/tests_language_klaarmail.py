"""Klaar-voor-afhalenmail in de mailtaal (tekstbatch 77T008)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import render_ready_for_pickup
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order, PickupLocation

EMOJI = " \U0001f956\U0001f525\U0001f60a"


def platte_tekst(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


@override_settings(LANGUAGE_CODE="nl")
class KlaarmailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.save()
        locatie = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel <i>",
            type="shop",
            is_active=True,
            address="Bakkerstraat 1, Zwolle",
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=locatie,
            pickup_date=date(2026, 3, 15),
            status="ready",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )

    def render(self, taal: str | None) -> tuple[str, str]:
        ids = {"order_id": self.order.pk}
        if taal is None:
            subject, html = render_ready_for_pickup(self.tenant.pk, ids)[:2]
        else:
            with presentatietaal(taal):
                subject, html = render_ready_for_pickup(self.tenant.pk, ids)[:2]
        return subject, platte_tekst(str(html))

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.render("nl")
        self.assertEqual(subject, "Je bestelling ligt klaar!" + EMOJI)
        for zin in (
            "Ophalen bij Winkel &lt;i&gt; - we kijken ernaar uit!",
            "Je bestelling ligt voor je klaar!",
            "Hoi Anna,",
            f"Je bestelling bij {self.tenant.name} ligt voor je klaar!",
            "Route plannen",
        ):
            self.assertIn(zin, tekst)

    def test_duits_frans_engels(self) -> None:
        subject, tekst = self.render("de")
        self.assertEqual(subject, "Deine Bestellung ist fertig!" + EMOJI)
        self.assertIn("Abholung bei Winkel &lt;i&gt; - wir freuen uns auf dich!", tekst)
        self.assertIn("Deine Bestellung liegt für dich bereit!", tekst)
        self.assertIn("Route planen", tekst)
        self.assertNotIn("ligt voor je klaar", tekst)
        subject, tekst = self.render("fr")
        self.assertEqual(subject, "Votre commande est prête !" + EMOJI)
        self.assertIn(f"Votre commande chez {self.tenant.name} vous attend !", tekst)
        self.assertIn("Plan your route", self.render("en")[1])

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("fr"):
            subject, tekst = self.render(None)
        self.assertEqual(subject, "Je bestelling ligt klaar!" + EMOJI)
        self.assertIn("Route plannen", tekst)
        self.assertNotIn("Planifier", tekst)
