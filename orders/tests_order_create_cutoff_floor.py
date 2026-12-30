"""Order-create fail-closed: product-besteltijd-floor weigert te-vroege datums (COMMIT_4).

De floor geldt alleen voor producten met een eigen ondergrens; normale producten
houden hun bestaande gedrag.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import Product, ProductPrice, VatCategory


class _FloorMixin:
    def _location(self, tenant: Tenant) -> PickupLocation:
        return PickupLocation.objects.create(
            tenant=tenant, name="Winkel", type="shop", is_active=True
        )

    def _product(self, tenant: Tenant, vat: VatCategory, *, min_days: int | None) -> Product:
        product = Product.objects.create(
            tenant=tenant,
            name="Bruidstaart",
            is_active=True,
            vat_category=vat,
            min_order_cutoff_days=min_days,
        )
        return product


class OrderCreateCutoffFloorTests(_FloorMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = None  # geen tijd-shift in de test
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        self.location = self._location(self.tenant)
        today = timezone.localdate()
        self.too_early = today + timedelta(days=2)
        self.late = today + timedelta(days=8)

    def _price(self, product: Product) -> None:
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=Decimal("50.00"),
            is_available=True,
        )

    def test_week_product_too_early_rejected(self) -> None:
        product = self._product(self.tenant, self.vat_laag, min_days=7)
        self._price(product)
        with self.assertRaises(ValueError) as ctx:
            create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=product.pk, quantity=1)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=self.too_early,
                pickup_location=self.location,
                tenant=self.tenant,
            )
        self.assertIn("Niet beschikbaar", str(ctx.exception))

    def test_week_product_late_enough_succeeds(self) -> None:
        product = self._product(self.tenant, self.vat_laag, min_days=7)
        self._price(product)
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=product.pk, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.late,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertIsNotNone(order)

    def test_normal_product_not_affected_by_floor(self) -> None:
        """Product zonder ondergrens mag op een vroege datum (geen bredere gedrag-wijziging)."""
        product = self._product(self.tenant, self.vat_laag, min_days=None)
        self._price(product)
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=product.pk, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.too_early,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertIsNotNone(order)


class OrderCreateFloorTenantIsolationTests(_FloorMixin, TwoTenantTestCase):
    def test_cannot_order_other_tenants_floor_product(self) -> None:
        """Tenant A's week-product is onzichtbaar in tenant B-context (tenant-isolatie)."""
        product_a = self._product(self.tenant, self.vat_laag, min_days=7)
        ProductPrice.objects.create(
            product=product_a,
            category=self.price_category,
            price=Decimal("50.00"),
            is_available=True,
        )
        location_b = self._location(self.other_tenant)
        late = timezone.localdate() + timedelta(days=8)
        with self.assertRaises(ValueError):
            create_order(
                customer=self.other_customer,
                lines=[OrderLineInput(product_id=product_a.pk, quantity=1)],
                fulfilment_type="pickup",
                payment_method="cod",
                pickup_date=late,
                pickup_location=location_b,
                tenant=self.other_tenant,
            )
