"""Herhaalorders moeten de prijscategorie van de klant gebruiken.

Bug (ontdekt 2026-06-07): `generate_due_order` gaf geen `price_category_slug`
mee aan `create_order`, waardoor elke herhaalorder op de default "retail"
categorie werd geprijsd - ook voor zakelijke klanten. Dit raakt zowel gewone
productprijzen als optieprijzen-per-categorie.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from products.models import PriceCategory, ProductPrice
from recurring_orders.services import generate_due_order
from recurring_orders.tests_command import (
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)


class RecurringCategoryPricingTests(MadeFlowTestCase):
    """De gegenereerde order prijst op de eigen categorie van de klant, niet op retail."""

    def setUp(self) -> None:
        super().setUp()
        # Zakelijke categorie naast de retail-default uit MadeFlowTestCase.
        self.wholesale = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Wholesale",
            slug="wholesale",
            display_incl_vat=False,
            is_active=True,
        )
        # _make_product zet een retail-prijs 5.00; wholesale krijgt 8.00.
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        ProductPrice.objects.create(
            product=self.product, category=self.wholesale, price=Decimal("8.00")
        )
        self.location = _make_pickup_location(self.tenant)
        # Zakelijke klant met eigen categorie.
        self.business_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Zakelijk BV",
            email="zakelijk@example.com",
            price_category=self.wholesale,
        )
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.business_customer,
            tenant=self.tenant,
            allows_on_account=True,
        )

    @patch("recurring_orders.services.generate.enqueue")
    def test_recurring_uses_customer_price_category(self, _mock_enqueue: MagicMock) -> None:
        """Herhaalorder van een zakelijke klant rekent de wholesale-prijs (8.00), niet retail (5.00)."""
        template = _make_template_order(
            self.tenant, self.business_customer, self.product, self.location
        )
        schedule = _make_schedule(
            self.tenant, self.business_customer, template, next_run=timezone.localdate()
        )

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.unit_price, Decimal("8.00"))

    @patch("recurring_orders.services.generate.enqueue")
    def test_recurring_applies_account_discount(self, _mock_enqueue: MagicMock) -> None:
        """Herhaalorder van een klant met per-klant korting prijst gekort: wholesale 8.00 - 10% = 7.20."""
        account = self.business_customer.customeraccount
        account.discount_percentage = Decimal("10")
        account.save(update_fields=["discount_percentage"])
        template = _make_template_order(
            self.tenant, self.business_customer, self.product, self.location
        )
        schedule = _make_schedule(
            self.tenant, self.business_customer, template, next_run=timezone.localdate()
        )

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.unit_price, Decimal("7.20"))
