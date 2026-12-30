"""Openingstijden in het afhaalblok van klantmails in de mailtaal (tekstbatch 73T006)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from core.translation_content import object_source_hash
from notifications.context._helpers import _get_pickup_context
from notifications.email_queue._renderers import render_order_confirmation
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order, PickupLocation, PickupLocationTranslation

ROOSTER = {
    str(dag): {"open": dag <= 5, "from": "08:00", "until": "17:00"} for dag in range(1, 8)
} | {"6": {"open": True, "from": "09:00", "until": "14:00"}}


def compact(html: str) -> str:
    return re.sub(r"\s*>\s*", ">", re.sub(r"\s*<\s*", "<", " ".join(html.split())))


class OpeningstijdenMailLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", opening_hours="Za 8-14"
        )
        PickupLocationTranslation.objects.create(
            tenant=self.tenant,
            location=self.location,
            field="opening_hours",
            language="de",
            text="Sa 8-14",
            translation_version=1,
            source_hash=object_source_hash(self.location, "pickup_location", "opening_hours"),
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("4.50"),
            pickup_date=date(2026, 6, 8),
            pickup_location=self.location,
        )

    def render(self, taal: str) -> str:
        with presentatietaal(taal):
            html = render_order_confirmation(self.tenant.pk, {"order_id": self.order.pk})[1]
        return compact(str(html))

    def test_vrije_tekst_vertaald_en_nl_ongewijzigd(self) -> None:
        duits = self.render("de")
        self.assertIn(">Öffnungszeiten</td>", duits)
        self.assertIn(">Sa 8-14</td>", duits)
        self.assertNotIn("Za 8-14", duits)
        nl = self.render("nl")
        self.assertIn(">Openingstijden</td>", nl)
        self.assertIn(">Za 8-14</td>", nl)
        self.assertNotIn('lang="nl">Za 8-14', nl)

    def test_verouderde_of_ontbrekende_vertaling_valt_terug_op_nl_gemarkeerd(self) -> None:
        self.assertIn('lang="nl">Za 8-14</td>', self.render("fr"))
        PickupLocation.objects.filter(pk=self.location.pk).update(opening_hours="Za 8-15")
        self.order.refresh_from_db()
        self.assertIn('lang="nl">Za 8-15</td>', self.render("de"))

    def test_rooster_geeft_dagen_in_de_mailtaal(self) -> None:
        PickupLocation.objects.filter(pk=self.location.pk).update(opening_schedule=ROOSTER)
        self.order.refresh_from_db()
        self.assertIn(">Mo-Fr 08:00-17:00, Sa 09:00-14:00</td>", self.render("en"))
        self.assertIn(">Lu-Ve 08:00-17:00, Sa 09:00-14:00</td>", self.render("fr"))
        self.assertIn(">Ma-Vr 08:00-17:00, Za 09:00-14:00</td>", self.render("nl"))

    def test_taal_van_request_lekt_niet_en_locatie_blijft_bron(self) -> None:
        with translation.override("de"):
            context = _get_pickup_context(self.order)
        self.assertEqual(
            (context["opening_hours"], context["opening_hours_nl"]), ("Za 8-14", False)
        )
        with presentatietaal("de"):
            context = _get_pickup_context(self.order)
        self.assertEqual(context["opening_hours"], "Sa 8-14")
        self.assertEqual(PickupLocation.objects.get(pk=self.location.pk).opening_hours, "Za 8-14")
