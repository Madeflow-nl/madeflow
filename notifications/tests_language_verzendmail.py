"""Bevestigingsmail bij post in de mailtaal (tekstbatch 77T003)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import render_order_confirmation
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order


def platte_tekst(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


@override_settings(LANGUAGE_CODE="nl")
class VerzendmailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.save()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            shipping_method="pakket",
            delivery_date=date(2026, 10, 8),
            production_date=date(2026, 10, 8),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            wants_invoice=True,
            shipping_name="Anna de Vries",
            shipping_address_1="Dorpsstraat 12a",
            shipping_postcode="1234AB",
            shipping_city="Ergens",
        )

    def render(self, taal: str | None) -> str:
        if taal is None:
            html = render_order_confirmation(self.tenant.pk, {"order_id": self.order.pk})[1]
        else:
            with presentatietaal(taal):
                html = render_order_confirmation(self.tenant.pk, {"order_id": self.order.pk})[1]
        return platte_tekst(str(html))

    def test_nl_woordelijk_gelijk(self) -> None:
        tekst = self.render("nl")
        naam = self.tenant.name
        for zin in (
            "We versturen donderdag 8 oktober",
            "Je bestelling is gelukt!",
            "Hoi Anna,",
            f"Bedankt voor je bestelling bij {naam}! We pakken je bestelling in de bakkerij in"
            " en versturen hem donderdag 8 oktober als pakket met PostNL.",
            "&#10003; Besteld Inpakken Onderweg",
            "Zodra je pakje onderweg is, krijg je een mail met de track &amp; trace.",
            "Je ontvangt je factuur in een aparte email.",
        ):
            self.assertIn(zin, tekst)

    def test_nl_brievenbuspakje_zonder_dag(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            shipping_method="brievenbuspakje", delivery_date=None
        )
        with self.assertLogs("notifications.context.order_lifecycle", level="WARNING"):
            tekst = self.render("nl")
        self.assertIn("We versturen je bestelling zo snel mogelijk", tekst)
        self.assertIn(
            "in de bakkerij in en versturen hem zo snel mogelijk als brievenbuspakje met PostNL.",
            tekst,
        )

    def test_duits_frans_engels(self) -> None:
        tekst = self.render("de")
        self.assertIn("Wir versenden am Donnerstag", tekst)
        self.assertIn("und schicken sie am Donnerstag", tekst)
        self.assertIn("als Paket mit PostNL.", tekst)
        self.assertIn("&#10003; Bestellt Verpacken Unterwegs", tekst)
        self.assertIn("Sobald dein Paket unterwegs ist", tekst)
        self.assertNotIn("We versturen", tekst)
        self.assertNotIn("Inpakken", tekst)
        Order.objects.filter(pk=self.order.pk).update(shipping_method="brievenbuspakje")
        tekst = self.render("fr")
        self.assertIn("Nous expédions le jeudi 8 octobre", tekst)
        self.assertIn("l'envoyons le jeudi 8 octobre en petit colis boîte aux lettres", tekst)
        self.assertIn("&#10003; Commandée Emballage En route", tekst)
        tekst = self.render("en")
        self.assertIn("send it on Thursday 8 October as a letterbox parcel with PostNL.", tekst)
        self.assertIn("View your order", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            tekst = self.render(None)
        self.assertIn("We versturen donderdag 8 oktober", tekst)
        self.assertIn("Inpakken", tekst)
        self.assertNotIn("Verpacken", tekst)
