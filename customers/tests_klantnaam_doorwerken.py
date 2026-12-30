"""Klant hernoemen op de klantkaart werkt door naar bestellingen (docs/features/bestelling-klantnaam.md)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order


class KlantHernoemenWerktDoorTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Cees Zandbergen"
        self.customer.save(update_fields=["name"])

    def _order(self, nummer: str, naam: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            total=Decimal("10.00"),
            order_number=nummer,
            billing_name=naam,
        )

    def _bewerk(self, naam: str) -> Any:
        return self.client.post(
            reverse("customers:customer_edit", args=[self.customer.pk]),
            {"name": naam, "email": self.customer.email, "same_as_billing": "on", "next": "detail"},
        )

    def test_hernoemen_neemt_bestellingen_met_de_oude_naam_mee(self) -> None:
        mee = self._order("KRS-1", "Cees Zandbergen")
        cadeau = self._order("KRS-2", "Oma Zandbergen")
        resp = self._bewerk("Kees Zandbergen")
        mee.refresh_from_db()
        cadeau.refresh_from_db()
        self.assertEqual(mee.billing_name, "Kees Zandbergen")
        self.assertEqual(cadeau.billing_name, "Oma Zandbergen")
        meldingen = [str(m) for m in get_messages(resp.wsgi_request)]
        self.assertIn(
            "Klantgegevens opgeslagen. De naam is ook op 1 bestelling aangepast.", meldingen
        )

    def test_zonder_naamwijziging_blijven_bestellingen_staan(self) -> None:
        anders = self._order("KRS-3", "Iemand Anders")
        resp = self._bewerk("Cees Zandbergen")
        anders.refresh_from_db()
        self.assertEqual(anders.billing_name, "Iemand Anders")
        meldingen = [str(m) for m in get_messages(resp.wsgi_request)]
        self.assertIn("Klantgegevens opgeslagen", meldingen)
