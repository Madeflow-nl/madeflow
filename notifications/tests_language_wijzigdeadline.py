"""Wijzigdeadline in klantmails als hele zinnen in de mailtaal (tekstbatches 73T004 en 73T005)."""

from __future__ import annotations

import re
from datetime import time
from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.context import build_order_confirmation_context
from notifications.context._helpers import _get_cutoff_parts
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order

ZIN = {
    "ander_moment": "Ander ophaalmoment? Wijzig de afhaaldatum of locatie tot {deadline}.",
    "aanpassen": "Bestelling aanpassen? Wijzig producten, afhaaldatum of locatie tot {deadline}.",
    "nog_een": "Nog een wijziging? Dat kan {deadline}.",
    "wijzigen": "Bestelling wijzigen? Dat kan {deadline}. Neem gerust contact met ons op!",
}
#: Het oude NL-fragment van `_get_cutoff_text` (tot 73T005) als orakel: NL blijft woordelijk gelijk.
OUD = {
    (0, False): "op de dag dat je afhaalt voor 14:00 uur",
    (0, True): "op de dag dat je bezorgd wordt voor 14:00 uur",
    (1, False): "de dag voor je afhaaldag voor 14:00 uur",
    (1, True): "de dag voor je bezorgdag voor 14:00 uur",
    (3, False): "3 dagen voor je afhaaldag voor 14:00 uur",
    (3, True): "3 dagen voor je bezorgdag voor 14:00 uur",
}


def tekst(soort: str, cutoff: dict[str, object] | None) -> str:
    html = render_to_string(
        "emails/components/_wijzig_deadline.html", {"soort": soort, "cutoff": cutoff}
    )
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class WijzigdeadlineLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(14, 0)
        self.tenant.save(update_fields=["cutoff_time"])

    def order(self, *, delivery: bool) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("4.50"),
            fulfilment_type="delivery" if delivery else "pickup",
        )

    def test_nl_gelijk_aan_de_oude_zin_in_elke_variant(self) -> None:
        for delivery in (False, True):
            order = self.order(delivery=delivery)
            for days in (0, 1, 3):
                self.tenant.order_cutoff_days = days
                for soort, zin in ZIN.items():
                    with self.subTest(delivery=delivery, days=days, soort=soort):
                        verwacht = zin.format(deadline=OUD[(days, delivery)])
                        self.assertEqual(
                            tekst(soort, _get_cutoff_parts(order, self.tenant)), verwacht
                        )

    def test_presentatietaal_vertaalt_hele_zin(self) -> None:
        cutoff = {"days": 2, "time": "14:00", "delivery": False}
        with presentatietaal("de"):
            self.assertEqual(
                tekst("aanpassen", cutoff),
                "Bestellung ändern? Ändere Produkte, Abholdatum oder Standort bis 14:00 Uhr, "
                "2 Tage vor deinem Abholtag.",
            )
        with presentatietaal("fr"):
            self.assertEqual(
                tekst("ander_moment", {**cutoff, "days": 1, "delivery": True}),
                "Autre créneau de retrait ? Modifiez la date ou le lieu de retrait jusqu’à 14:00 "
                "la veille de votre livraison.",
            )

    def test_bevestigingsmail_toont_de_zin_en_request_taal_lekt_niet(self) -> None:
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["order_cutoff_days"])
        order = self.order(delivery=False)
        with presentatietaal("en"):
            context = build_order_confirmation_context(order)
            html = render_to_string("emails/order_confirmed_pickup.html", context)
        self.assertIn("Want to change your order?", html)
        self.assertIn("until 14:00 the day before your collection day.", html)
        with translation.override("en"):
            self.assertIn("Bestelling aanpassen?", tekst("aanpassen", context["cutoff"]))

    def test_op_rekening_en_wijzigingsmail_in_de_mailtaal(self) -> None:
        cutoff = {"days": 0, "time": "14:00", "delivery": True}
        with presentatietaal("de"):
            self.assertEqual(
                tekst("wijzigen", cutoff),
                "Bestellung anpassen? Das geht bis 14:00 Uhr an deinem Liefertag. "
                "Melde dich gerne bei uns!",
            )
        with presentatietaal("en"):
            self.assertEqual(
                tekst("nog_een", {**cutoff, "days": 3, "delivery": False}),
                "Another change? You can do so until 14:00, 3 days before your collection day.",
            )
