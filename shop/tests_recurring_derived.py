"""COMMIT_6: recurring `_bulk_resolve_prices` afgeleide/variant safety-net.

Aparte file van shop/tests_recurring.py om die onder het 400-regel budget te
houden (ADR-0001). Dekt dat een afgeleide categorie zonder gematerialiseerde
prijs via resolve_price wordt berekend i.p.v. None, en dat een variant daarbij
vanaf de eigen basis rekent (niet de parent).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING

from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from products.models import Product
from recurring_orders.models import OrderSchedule

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from orders.models import PickupLocation


@override_settings(ROOT_URLCONF="shop.urls")
class RecurringDerivedFallbackTests(MadeFlowTestCase):
    """`_bulk_resolve_prices` valt voor misses terug op de canonieke resolver."""

    def _build_schedule(self, product: Product) -> OrderSchedule:
        from orders.models import PickupLocation
        from orders.models.order_line import OrderLine

        loc = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1, 1234 AB Teststad"
        )
        template = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=loc,
        )
        OrderLine.objects.create(
            order=template,
            product=product,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )
        from django.apps import apps as live_apps

        from recurring_orders._backfill_schedule_templates import ensure_template_for_schedule

        template_obj, _ = ensure_template_for_schedule(live_apps, schedule)
        if template_obj is not None:
            schedule.template = template_obj
            schedule.save(update_fields=["template", "updated_at"])
        return schedule

    def test_derived_category_without_materialized_price_falls_back(self) -> None:
        from products.models import PriceCategory, ProductPrice
        from shop.views.recurring import _bulk_resolve_prices

        product = Product.objects.create(
            tenant=self.tenant, name="Speculaas", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        horeca = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            source_category=self.price_category,
            discount_percentage=Decimal("10.00"),
        )  # geen gematerialiseerde horeca-prijs
        schedule = self._build_schedule(product)

        resolved = _bulk_resolve_prices([schedule], horeca)
        # safety-net: 5.00 * 0.9 = 4.50 (vóór de fix: None)
        self.assertEqual(resolved[product.id], Decimal("4.50"))

    def test_variant_derived_falls_back_to_variant_base(self) -> None:
        from products.models import PriceCategory, ProductPrice
        from shop.views.recurring import _bulk_resolve_prices

        parent = Product.objects.create(
            tenant=self.tenant, name="Taart", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=parent, category=self.price_category, price=Decimal("20.00"), is_available=True
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Halve taart",
            vat_category=self.vat_laag,
            is_active=True,
            parent=parent,
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("12.00"), is_available=True
        )
        horeca = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            source_category=self.price_category,
            discount_percentage=Decimal("10.00"),
        )
        schedule = self._build_schedule(variant)

        resolved = _bulk_resolve_prices([schedule], horeca)
        # variant-eigen basis 12.00 * 0.9 = 10.80 (niet parent 20.00 -> 18.00)
        self.assertEqual(resolved[variant.id], Decimal("10.80"))


@override_settings(ROOT_URLCONF="shop.urls")
class RecurringAccountDiscountTests(RecurringDerivedFallbackTests):
    """COMMIT_4: `_bulk_resolve_prices` past de persoonlijke klantkorting toe."""

    def _account(self, pct: Decimal) -> CustomerAccount:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        user = User.objects.create(username="rec-disc@k.nl", email="rec-disc@k.nl")
        return CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, discount_percentage=pct
        )

    def test_account_discount_applied_to_bulk_prices(self) -> None:
        from products.models import ProductPrice
        from shop.views.recurring import _bulk_resolve_prices

        product = Product.objects.create(
            tenant=self.tenant, name="Stol", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00"), is_available=True
        )
        schedule = self._build_schedule(product)
        account = self._account(Decimal("10"))

        # Zonder account: vol tarief.
        self.assertEqual(
            _bulk_resolve_prices([schedule], self.price_category)[product.id], Decimal("5.00")
        )
        # Met account: 5.00 -10% = 4.50.
        self.assertEqual(
            _bulk_resolve_prices([schedule], self.price_category, account)[product.id],
            Decimal("4.50"),
        )

    def _build_schedule_at(self, product: Product, location: PickupLocation) -> OrderSchedule:
        """Als `_build_schedule`, maar met een gedeelde PickupLocation zodat
        meerdere schedules niet botsen op de unique (tenant, name)-constraint."""
        from django.apps import apps as live_apps

        from orders.models.order_line import OrderLine
        from recurring_orders._backfill_schedule_templates import ensure_template_for_schedule

        template = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("3.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=location,
        )
        OrderLine.objects.create(
            order=template,
            product=product,
            quantity=1,
            unit_price=Decimal("3.00"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.25"),
            tax_rate=Decimal("0.0900"),
        )
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=False,
        )
        template_obj, _ = ensure_template_for_schedule(live_apps, schedule)
        if template_obj is not None:
            schedule.template = template_obj
            schedule.save(update_fields=["template", "updated_at"])
        return schedule

    def test_account_discount_adds_no_queries(self) -> None:
        """N+1-guard: de korting (pure rekenkunde) voegt geen query per product toe."""
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from orders.models import PickupLocation
        from products.models import ProductPrice
        from shop.views.recurring import _bulk_resolve_prices

        location = PickupLocation.objects.create(
            tenant=self.tenant, name="N+1 Winkel", address="Teststraat 9"
        )
        schedules = []
        for i in range(4):
            product = Product.objects.create(
                tenant=self.tenant, name=f"Brood {i}", vat_category=self.vat_laag, is_active=True
            )
            ProductPrice.objects.create(
                product=product,
                category=self.price_category,
                price=Decimal("3.00"),
                is_available=True,
            )
            schedules.append(self._build_schedule_at(product, location))
        account = self._account(Decimal("10"))

        with CaptureQueriesContext(connection) as without_account:
            _bulk_resolve_prices(schedules, self.price_category)
        with CaptureQueriesContext(connection) as with_account:
            _bulk_resolve_prices(schedules, self.price_category, account)
        self.assertEqual(len(with_account.captured_queries), len(without_account.captured_queries))
