"""Bevestigingsmail afhalen en bezorgen in de mailtaal (tekstbatches 77T001 en 77T002)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.context import build_order_confirmation_context
from notifications.email_queue.render_language import presentatietaal
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from orders.models import Order, PickupLocation


def platte_tekst(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class BevestigingsmailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna <b>de</b> Vries"
        self.customer.save()
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="Winkel Zuid")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("4.50"),
            pickup_date=date(2026, 6, 8),
            pickup_location=locatie,
            payment_method="cod",
            wants_invoice=True,
        )

    def render(self, taal: str) -> tuple[str, str]:
        with presentatietaal(taal):
            resultaat = MAIL_TYPE_REGISTRY["order_confirmation"](
                self.tenant.pk, {"order_id": self.order.pk}
            )
        subject, html = str(resultaat[0]), str(resultaat[1])
        return subject, html

    def test_nl_blijft_gelijk(self) -> None:
        subject, html = self.render("nl")
        self.assertEqual(subject, "Je bestelling is gelukt, Anna!")
        tekst = platte_tekst(html)
        for zin in (
            "Ophalen op 08-06-2026 bij Winkel Zuid",
            "Je bestelling is gelukt!",
            "Hoi Anna,",
            f"Bedankt voor je bestelling bij {self.tenant.name}! We gaan direct voor je aan de slag.",
            "Je betaalt bij afhalen. Neem contant geld of een pinpas mee.",
            "Je ontvangt je factuur in een aparte email.",
        ):
            self.assertIn(zin, tekst)

    def test_duits_en_frans(self) -> None:
        subject, html = self.render("de")
        self.assertEqual(subject, "Deine Bestellung ist eingegangen, Anna!")
        tekst = platte_tekst(html)
        self.assertIn("Abholung am 08.06.2026 bei Winkel Zuid", tekst)
        self.assertIn("Hallo Anna,", tekst)
        self.assertIn("Du bezahlst bei der Abholung. Bring Bargeld oder eine Bankkarte mit.", tekst)
        self.assertNotIn("Je betaalt bij afhalen", tekst)
        subject, html = self.render("fr")
        self.assertIn("Votre commande est confirmée !", platte_tekst(html))

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("en"):
            context = build_order_confirmation_context(self.order)
        self.assertEqual(context["subject"], "Je bestelling is gelukt, Anna!")

    def test_bezorgmail_en_kaartkoppen(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            fulfilment_type="delivery", delivery_date=date(2026, 6, 9)
        )
        subject, html = self.render("nl")
        tekst = platte_tekst(html)
        self.assertIn(
            f"Bedankt voor je bestelling bij {self.tenant.name}! We gaan direct voor je aan de "
            "slag en bezorgen op 09-06-2026.",
            tekst,
        )
        self.assertIn(
            "Je betaalt bij bezorging. Houd contant geld of een pinapparaat klaar.", tekst
        )
        self.assertIn("Jouw gegevens", tekst)
        subject, html = self.render("de")
        tekst = platte_tekst(html)
        self.assertIn("Lieferung am 09.06.2026", tekst)
        self.assertIn("und liefern am 09.06.2026.", tekst)
        self.assertIn("Deine Angaben", tekst)
        self.assertIn("Deine Bestellung", tekst)
        self.assertNotIn("Je ontvangt je factuur", tekst)

    def test_kaartkop_lekt_niet_uit_request(self) -> None:
        with translation.override("en"):
            html = render_to_string(
                "emails/components/_customer_details.html",
                {"customer_details": [{"label": "Naam", "value": "An"}]},
            )
        self.assertIn("Jouw gegevens", html)
