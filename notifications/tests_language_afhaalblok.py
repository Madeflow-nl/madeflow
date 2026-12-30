"""Afhaal-, bezorg- en activatieblok van klantmails in de presentatietaal (tekstbatch 73T003)."""

from __future__ import annotations

import re
from datetime import date, time
from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.context._helpers import _format_date, _get_pickup_context
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order, PickupLocation, PickupSlot

MAANDAG = date(2026, 6, 8)  # isoweekday 1


def platte_tekst(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class AfhaalblokLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.time_slots_enabled = True
        self.tenant.save(update_fields=["time_slots_enabled"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel A", address="Markt 1", is_active=True
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=1,
            start_time=time(10, 0),
            end_time=time(11, 0),
        )

    def order(self, start: time = time(10, 0)) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            pickup_date=MAANDAG,
            pickup_location=self.location,
            pickup_time_start=start,
        )

    def blok(self, naam: str, context: dict[str, str]) -> str:
        return platte_tekst(render_to_string(f"emails/components/_{naam}_block.html", context))

    def test_nl_blijft_gelijk(self) -> None:
        context = _get_pickup_context(self.order())
        self.assertEqual(context["pickup_date"], "08-06-2026")
        self.assertEqual(context["pickup_time_window"], "Tussen 10:00 en 11:00")
        tekst = self.blok("pickup", {**context, "google_maps_url": "https://maps.example"})
        self.assertEqual(
            tekst,
            "Afhaalgegevens Ophalen op 08-06-2026 Tijd Tussen 10:00 en 11:00 Locatie Winkel A "
            "Adres Markt 1 Bekijk op Google Maps",
        )
        bezorg = self.blok(
            "delivery",
            {
                "delivery_date": "08-06-2026",
                "delivery_company": "Bv",
                "delivery_name": "An",
                "delivery_address": "Weg 2",
                "delivery_postcode_city": "8000 AA Zwolle",
            },
        )
        self.assertEqual(
            bezorg,
            "Bezorggegevens Bezorgen op 08-06-2026 Bedrijf Bv T.a.v. An Adres Weg 2 "
            "Plaats 8000 AA Zwolle",
        )

    def test_presentatietaal_vertaalt_blokken_tijd_en_datum(self) -> None:
        with presentatietaal("de"):
            context = _get_pickup_context(self.order())
            self.assertEqual(context["pickup_date"], "08.06.2026")
            self.assertEqual(context["pickup_time_window"], "Zwischen 10:00 und 11:00")
            tekst = self.blok("pickup", context)
            self.assertIn("Angaben zur Abholung Abholung am 08.06.2026 Uhrzeit", tekst)
            self.assertIn("Lieferung am", self.blok("delivery", {"delivery_date": "x"}))
        with presentatietaal("fr"):
            self.assertEqual(_format_date(MAANDAG), "08/06/2026")
        with presentatietaal("en"):
            # Blok na plaatsing verwijderd: alleen de starttijd.
            self.assertEqual(
                _get_pickup_context(self.order(time(9, 0)))["pickup_time_window"], "From 09:00"
            )

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("en"):
            context = _get_pickup_context(self.order())
            self.assertEqual(context["pickup_time_window"], "Tussen 10:00 en 11:00")
            self.assertIn("Afhaalgegevens", self.blok("pickup", context))
            self.assertEqual(_format_date(MAANDAG), "08-06-2026")

    def test_activatieblok_in_mailtaal_en_waarden_geescaped(self) -> None:
        context = {"activation_factuurritme": "<b>1x</b>", "activation_deadline": "lundi & mardi"}
        with presentatietaal("fr"):
            html = render_to_string("emails/components/_activation_block.html", context)
        tekst = platte_tekst(html)
        self.assertIn("Confirmez votre commande récurrente", tekst)
        self.assertIn("Votre commande est payée.", tekst)
        self.assertIn("&lt;b&gt;1x&lt;/b&gt; par prélèvement automatique.", html)
        self.assertIn("Si vous ne confirmez pas avant le lundi &amp; mardi,", html)
        with translation.override("en"):
            nl = platte_tekst(render_to_string("emails/components/_activation_block.html", context))
        self.assertIn("Bevestig je vaste bestelling Je bestelling is betaald.", nl)
