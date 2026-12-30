"""Opties uit template-regels moeten meekomen in elke gegenereerde recurring run.

Aparte testfile naast tests_command.py omdat dat file dicht tegen het
architecture-size-budget (400 regels) aan zit. Hergebruikt de _make_*
helpers uit tests_command zodat fixtures niet drift.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order
from products.models import Product, ProductOption, ProductPrice
from recurring_orders.services import generate_due_order
from recurring_orders.tests_command import (
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)


class GenerateDueOrderOptionsTests(MadeFlowTestCase):
    """Opties uit template-regels moeten meekomen in elke gegenereerde run."""

    def setUp(self) -> None:
        super().setUp()
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )

    def _make_template_with_options(self, product: Product, option: ProductOption) -> Order:
        """Template-order met OrderLine waarvan selected_options-snapshot
        verwijst naar de meegegeven optie (formaat zoals _resolve_selected_options).
        """
        template = _make_template_order(self.tenant, self.customer, product, self.location)
        line = template.lines.first()
        assert line is not None
        line.selected_options = [
            {"id": str(option.id), "name": option.name, "price": str(option.price_adjustment)}
        ]
        line.save(update_fields=["selected_options"])
        return template

    @patch("recurring_orders.services.generate.enqueue")
    def test_recurring_order_includes_selected_options(self, mock_enqueue: MagicMock) -> None:
        """Snapshot-opties in template-line worden meegenomen naar de nieuwe order."""
        option = ProductOption.objects.create(
            product=self.product,
            name="Glutenvrij",
            price_adjustment=Decimal("0.50"),
        )
        template = self._make_template_with_options(self.product, option)
        schedule = _make_schedule(
            self.tenant, self.customer, template, next_run=timezone.localdate()
        )

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        line = order.lines.first()
        assert line is not None
        self.assertEqual(len(line.selected_options), 1)
        self.assertEqual(line.selected_options[0]["id"], str(option.id))
        self.assertEqual(line.selected_options[0]["name"], "Glutenvrij")

    @patch("recurring_orders.services.generate.enqueue")
    def test_recurring_order_includes_options_on_variants(self, mock_enqueue: MagicMock) -> None:
        """Bij variant-product hangen opties aan de parent. _resolve_selected_options
        zoekt automatisch bij parent, dus opties moeten ook hier meekomen.
        """
        parent = self.product
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood variant",
            variant_name="Half",
            vat_category=self.vat_laag,
            parent=parent,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("3.00")
        )
        option_on_parent = ProductOption.objects.create(
            product=parent,
            name="Gesneden",
            price_adjustment=Decimal("0.30"),
        )
        template = self._make_template_with_options(variant, option_on_parent)
        schedule = _make_schedule(
            self.tenant, self.customer, template, next_run=timezone.localdate()
        )

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.product_id, variant.id)
        self.assertEqual(len(line.selected_options), 1)
        self.assertEqual(line.selected_options[0]["name"], "Gesneden")

    @patch("recurring_orders.services.generate.enqueue")
    def test_selected_options_empty_handled_gracefully(self, mock_enqueue: MagicMock) -> None:
        """Template-line zonder opties mag niet crashen; lege opties in nieuwe order."""
        template = _make_template_order(self.tenant, self.customer, self.product, self.location)
        line = template.lines.first()
        assert line is not None
        line.selected_options = []
        line.save(update_fields=["selected_options"])
        schedule = _make_schedule(
            self.tenant, self.customer, template, next_run=timezone.localdate()
        )

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        new_line = order.lines.first()
        assert new_line is not None
        self.assertEqual(new_line.selected_options, [])

    @patch("recurring_orders.services.generate.enqueue")
    def test_stale_option_filtered_silently(self, mock_enqueue: MagicMock) -> None:
        """Optie die sinds template-creatie is geinactiveerd, wordt overgeslagen
        door _resolve_selected_options (filter is_active=True). Geen crash.
        """
        option = ProductOption.objects.create(
            product=self.product,
            name="Vervallen optie",
            price_adjustment=Decimal("1.00"),
        )
        template = self._make_template_with_options(self.product, option)
        option.is_active = False
        option.save(update_fields=["is_active"])
        schedule = _make_schedule(
            self.tenant, self.customer, template, next_run=timezone.localdate()
        )

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        new_line = order.lines.first()
        assert new_line is not None
        self.assertEqual(new_line.selected_options, [])
