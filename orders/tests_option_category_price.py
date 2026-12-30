"""Tests voor optieprijs-per-prijscategorie bij order-aanmaak (COMMIT_3).

De afrekenkant: `_resolve_selected_options` resolved de optieprijs per
prijscategorie via `resolve_option_adjustment` en weigert fail-closed een
optie die voor de klant-categorie onbeschikbaar is. Webshop, kassa en
recurring lopen allemaal door `create_order` -> `_create_order_line`.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import (
    PriceCategory,
    Product,
    ProductOption,
    ProductOptionPrice,
    ProductPrice,
)


class OrderCreateOptionCategoryPriceTests(MadeFlowTestCase):
    """Per-categorie optieprijs in de orderline-snapshot + fail-closed reject."""

    def setUp(self) -> None:
        super().setUp()
        # retail = self.price_category (default, display_incl_vat=True).
        self.zakelijk = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Zakelijk",
            slug="zakelijk",
            display_incl_vat=False,
            is_active=True,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("2.00")
        )
        ProductPrice.objects.create(
            product=self.product, category=self.zakelijk, price=Decimal("2.00")
        )
        # Flat B1-bedrag bewust hoog, zodat tests bewijzen dat de per-categorie
        # rij wint (niet de flat terugval).
        self.option = ProductOption.objects.create(
            product=self.product,
            name="Gesneden",
            price_adjustment=Decimal("9.99"),
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="afhaal", type="pickup", is_active=True
        )

    def _create_order(
        self,
        customer: Customer,
        slug: str,
        *,
        selected_option_ids: list[int] | None = None,
        account: CustomerAccount | None = None,
    ) -> Order:
        line = OrderLineInput(
            product_id=self.product.id,
            quantity=1,
            selected_option_ids=selected_option_ids or [],
        )
        order, _ = create_order(
            customer=customer,
            lines=[line],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug=slug,
            pickup_date=date.today() + timedelta(days=7),
            pickup_location=self.location,
            account=account,
        )
        return order

    def test_business_customer_pays_category_adjustment(self) -> None:
        """Zakelijke categorie met rij 0.40 -> snapshot bevat 0.40, niet de flat 9.99."""
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.zakelijk,
            price_adjustment=Decimal("0.40"),
            is_available=True,
        )
        customer = Customer.objects.create(
            tenant=self.tenant, name="Zakelijk BV", price_category=self.zakelijk
        )
        order = self._create_order(
            customer, self.zakelijk.slug, selected_option_ids=[self.option.id]
        )
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.selected_options[0]["price"], "0.40")
        # 2.00 brood + 0.40 optie = 2.40 excl in unit_price.
        self.assertEqual(line.unit_price, Decimal("2.40"))

    def test_retail_customer_free_when_category_row_zero(self) -> None:
        """Retail-rij 0.00 -> snapshot 0.00 (gratis voor particulier)."""
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.price_category,
            price_adjustment=Decimal("0.00"),
            is_available=True,
        )
        customer = Customer.objects.create(
            tenant=self.tenant, name="Particulier", price_category=self.price_category
        )
        order = self._create_order(
            customer, self.price_category.slug, selected_option_ids=[self.option.id]
        )
        line = order.lines.first()
        assert line is not None
        self.assertEqual(line.selected_options[0]["price"], "0.00")

    def test_unavailable_option_fails_closed(self) -> None:
        """Optie met is_available=False voor de klant-categorie -> reject, geen order."""
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.price_category,
            price_adjustment=Decimal("0.40"),
            is_available=False,
        )
        customer = Customer.objects.create(
            tenant=self.tenant, name="Particulier", price_category=self.price_category
        )
        before = Order.objects.count()
        with self.assertRaises(ValueError):
            self._create_order(
                customer, self.price_category.slug, selected_option_ids=[self.option.id]
            )
        # Fail-closed: transactie teruggerold, geen order opgeslagen.
        self.assertEqual(Order.objects.count(), before)

    def test_account_discount_applies_on_category_adjustment(self) -> None:
        """discount_includes_options=True kort bovenop het per-categorie-bedrag."""
        ProductOptionPrice.objects.create(
            option=self.option,
            category=self.zakelijk,
            price_adjustment=Decimal("1.00"),
            is_available=True,
        )
        customer = Customer.objects.create(
            tenant=self.tenant, name="Zakelijk BV", price_category=self.zakelijk
        )
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=customer,
            tenant=self.tenant,
            discount_percentage=Decimal("10"),
            discount_includes_options=True,
        )
        order = self._create_order(
            customer,
            self.zakelijk.slug,
            selected_option_ids=[self.option.id],
            account=account,
        )
        line = order.lines.first()
        assert line is not None
        # 1.00 - 10% = 0.90 in de snapshot.
        self.assertEqual(line.selected_options[0]["price"], "0.90")


class OrderCreateOptionRecurringTests(MadeFlowTestCase):
    """Recurring her-resolved de optieprijs live; het stale template-snapshot wint niet."""

    def setUp(self) -> None:
        super().setUp()
        from recurring_orders.tests_command import (
            _make_pickup_location,
            _make_product,
            _make_schedule,
            _make_template_order,
        )

        self._make_schedule = _make_schedule
        self._make_template_order = _make_template_order
        self.product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )

    @patch("recurring_orders.services.generate.enqueue")
    def test_recurring_reresolves_category_adjustment(self, _mock_enqueue: MagicMock) -> None:
        """Live ProductOptionPrice wint van het bevroren bedrag in de template-snapshot."""
        from recurring_orders.services import generate_due_order

        option = ProductOption.objects.create(
            product=self.product,
            name="Gesneden",
            price_adjustment=Decimal("9.99"),
        )
        # Live per-categorie bedrag voor de (retail) klant-categorie.
        ProductOptionPrice.objects.create(
            option=option,
            category=self.price_category,
            price_adjustment=Decimal("0.40"),
            is_available=True,
        )
        template = self._make_template_order(
            self.tenant, self.customer, self.product, self.location
        )
        line = template.lines.first()
        assert line is not None
        # Stale snapshot-bedrag dat NIET hergebruikt mag worden.
        line.selected_options = [{"id": str(option.id), "name": option.name, "price": "5.55"}]
        line.save(update_fields=["selected_options"])
        schedule = self._make_schedule(
            self.tenant, self.customer, template, next_run=timezone.localdate()
        )

        with self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(schedule)

        assert order is not None
        gen_line = order.lines.first()
        assert gen_line is not None
        # Live geresolved (0.40), niet het stale snapshot (5.55) of de flat (9.99).
        self.assertEqual(gen_line.selected_options[0]["price"], "0.40")
