"""Spec 47: de bakkerijkant van een cadeauorder die via de echte checkout binnenkwam.

Productie telt één cadeaubroodje, de pakbon noemt het en zegt "Niets te betalen",
de statuspagina meldt betaald zonder betaallink en een gevraagde factuur is meteen
voldaan, allemaal zonder Payment. Met betaalde extra's gelden de gewone teksten.
De orders ontstaan via ``POST /api/orders/`` met het token of de code uit de
cadeaumail (``gifts.tests_campaign_journey.GiftJourneyBase``).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse
from rest_framework.test import APIClient

from gifts.tests_campaign_journey import GiftJourneyBase
from orders.models import Order
from orders.services.invoice_service import create_invoice_for_order
from payments.models import Payment
from production.services._production import get_order_quantities


class GiftBakerySideTests(GiftJourneyBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number, self.tenant.btw_number = "12345678", "NL001234567B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()

    def order_with_gift(self, email: str, **fields: Any) -> Order:
        self.signup(email)
        token = self.order_tokens(self.gift_mails_to(email)[0])[0]
        response = self.place_order(email, gift_token=token, **fields)
        self.assertEqual(response.status_code, 201, response.content)
        return Order.objects.get(pk=response.json()["order_id"])

    def quantities(self, order: Order) -> dict[str, int]:
        assert order.production_date is not None
        rows = get_order_quantities(self.tenant, order.production_date)
        return {row["product_name"]: row["order_qty"] for row in rows}

    def status(self, order: Order) -> dict[str, Any]:
        api = APIClient(HTTP_HOST=self.tenant.get_shop_domain())
        response = api.get(f"/api/orders/{order.tracking_token}/status/", secure=True)
        self.assertEqual(response.status_code, 200, response.content)
        data: dict[str, Any] = response.json()
        return data

    def test_zero_order_is_one_gift_bread_with_nothing_to_pay_everywhere(
        self, *_mocks: Any
    ) -> None:
        order = self.order_with_gift("sam@example.com")
        self.assertEqual((order.total, order.payment_method), (Decimal("0.00"), ""))
        self.assertEqual(self.quantities(order), {"Broodje als cadeautje": 1})

        slip = self.client.get(reverse("orders:packing_slip", args=[order.pk]))
        self.assertEqual(slip.status_code, 200)
        self.assertContains(slip, "Broodje als cadeautje")
        self.assertContains(slip, "Niets te betalen")

        status = self.status(order)
        self.assertEqual(status["payment_status"], "paid")
        self.assertEqual(status["total"], "0.00")
        self.assertNotIn("checkout_url", status)

        invoice = create_invoice_for_order(order, self.tenant)
        self.assertTrue(invoice.is_paid)
        self.assertEqual(invoice.total_incl_vat, Decimal("0.00"))
        self.assertFalse(Payment.objects.filter(order=order).exists())

    def test_paid_extras_are_produced_and_billed_as_usual(self, *_mocks: Any) -> None:
        order = self.order_with_gift(
            "anne@example.com",
            lines=[{"product_id": self.extra.pk, "quantity": 2}],
            payment_method="cod",
        )
        self.assertEqual(order.total, Decimal("2.18"))
        self.assertEqual(self.quantities(order), {"Broodje als cadeautje": 1, "Krentenbol": 2})

        slip = self.client.get(reverse("orders:packing_slip", args=[order.pk]))
        self.assertContains(slip, "Te voldoen bij afhalen")
        self.assertNotContains(slip, "Niets te betalen")
        self.assertEqual(self.status(order)["payment_status"], "cod")
        invoice = create_invoice_for_order(order, self.tenant)
        self.assertEqual(invoice.total_incl_vat, Decimal("2.18"))
        self.assertFalse(Payment.objects.filter(order=order).exists())
