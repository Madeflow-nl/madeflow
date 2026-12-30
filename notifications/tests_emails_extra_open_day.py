"""Openingstijden in het afhaalblok van de mails op een extra open dag.

Het afhaalblok (`_pickup_block.html`) is gedeeld door de bevestiging, de
op-rekening-mail, klaar-voor-afhalen en datum-gewijzigd. Op een extra open dag
moet daar de tijd van die dag staan, niet de gewone weektekst.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.context import (
    build_order_confirmation_context,
    build_pickup_date_changed_context,
)
from notifications.context._helpers import _opening_hours_for
from orders.models import Order, PickupLocation

WOENSDAG = date(2026, 12, 23)
DONDERDAG = date(2026, 12, 24)


class EmailExtraOpenDayTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Voorbeeld",
            open_days=[4, 5, 6, 7],
            opening_hours="Do-Zo 08:00-13:00",
            extra_open_days={"2026-12-23": {"from": "08:00", "until": "12:00"}},
            is_active=True,
        )

    def _order(self, pickup_date: date | None, location: PickupLocation | None) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            pickup_date=pickup_date,
            pickup_location=location,
        )

    def test_extra_dag_toont_de_tijden_van_die_dag(self) -> None:
        order = self._order(WOENSDAG, self.location)
        self.assertEqual(_opening_hours_for(order), "Wo 23 dec 08:00-12:00")
        ctx = build_order_confirmation_context(order)
        self.assertEqual(ctx["opening_hours"], "Wo 23 dec 08:00-12:00")

    def test_gewone_dag_houdt_de_weektekst(self) -> None:
        order = self._order(DONDERDAG, self.location)
        self.assertEqual(
            build_order_confirmation_context(order)["opening_hours"], "Do-Zo 08:00-13:00"
        )

    def test_zonder_locatie_of_datum(self) -> None:
        self.assertEqual(_opening_hours_for(self._order(WOENSDAG, None)), "")
        self.assertEqual(_opening_hours_for(self._order(None, self.location)), "Do-Zo 08:00-13:00")

    def test_datum_gewijzigd_mail_volgt_de_nieuwe_dag(self) -> None:
        order = self._order(WOENSDAG, self.location)
        ctx = build_pickup_date_changed_context(order, DONDERDAG)
        self.assertEqual(ctx["opening_hours"], "Wo 23 dec 08:00-12:00")

    def test_afhaalblok_rendert_de_dagtijden(self) -> None:
        order = self._order(WOENSDAG, self.location)
        html = render_to_string(
            "emails/components/_pickup_block.html", build_order_confirmation_context(order)
        )
        self.assertIn("Wo 23 dec 08:00-12:00", html)
        self.assertNotIn("Do-Zo 08:00-13:00", html)

    def test_datum_als_tekst_op_een_order_in_het_geheugen(self) -> None:
        # Volledige testsuite 15 nov 2026: een net gemaakte order kan de datum als tekst dragen.
        order = self._order(WOENSDAG, self.location)
        order.pickup_date = "2026-12-23"
        self.assertEqual(_opening_hours_for(order), "Wo 23 dec 08:00-12:00")
        order.pickup_date = "geen datum"
        self.assertEqual(_opening_hours_for(order), "Do-Zo 08:00-13:00")

    def test_extra_dag_in_een_andere_taal_volgt_de_datumopmaak_van_die_taal(self) -> None:
        # De dagafkorting loopt via dezelfde vertaalroute als het weekrooster (73T006).
        from django.utils import translation

        with translation.override("en"):
            tekst = self.location.opening_hours_on(WOENSDAG)
        self.assertIn("23 Dec", tekst)
        self.assertTrue(tekst.endswith("08:00-12:00"))
