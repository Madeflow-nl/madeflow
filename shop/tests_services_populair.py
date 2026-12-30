"""Populaire producten: meest besteld in 30 dagen, tenant-gescoped (docs/features/winkelweergave.md)."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from products.models import Product
from shop.services.populair import populaire_product_ids


class PopulairTests(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 6, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.brood = self._product(self.tenant, "Brood")
        self.koffie = self._product(self.tenant, "Koffie")
        self.zak = Product.objects.create(
            tenant=self.tenant, name="Koffie", variant_name="1 kg", parent=self.koffie
        )
        self.verzend = Product.objects.create(
            tenant=self.tenant, name="Pakket", is_shipping_fee=True, shipping_kind="pakket"
        )

    def _product(self, tenant: Tenant, naam: str) -> Product:
        return Product.objects.create(tenant=tenant, name=naam, is_active=True)

    def _bestel(self, tenant: Tenant, product: Product, keer: int, dagen_terug: int = 1) -> None:
        for _ in range(keer):
            order = Order.objects.create(
                tenant=tenant,
                customer=self.customer if tenant == self.tenant else self.other_customer,
                order_date=timezone.now(),
                total=Decimal("1"),
            )
            Order.objects.filter(pk=order.pk).update(
                created_at=timezone.now() - timedelta(days=dagen_terug)
            )
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=1,
                unit_price=Decimal("1"),
                total_price=Decimal("1"),
            )

    def test_volgorde_en_variant_telt_voor_hoofdproduct(self) -> None:
        self._bestel(self.tenant, self.brood, 2)
        self._bestel(self.tenant, self.zak, 3)
        self._bestel(self.tenant, self.verzend, 9)
        with self.assertNumQueries(1):
            ids = populaire_product_ids(self.tenant)
        self.assertEqual(ids, [self.koffie.pk, self.brood.pk])

    def test_ouder_dan_30_dagen_telt_niet(self) -> None:
        self._bestel(self.tenant, self.brood, 1, dagen_terug=31)
        self.assertEqual(populaire_product_ids(self.tenant), [])

    def test_andere_bakkerij_telt_niet(self) -> None:
        vreemd = self._product(self.other_tenant, "Vreemd")
        self._bestel(self.other_tenant, vreemd, 5)
        self._bestel(self.tenant, self.brood, 1)
        self.assertEqual(populaire_product_ids(self.tenant), [self.brood.pk])
        self.assertEqual(populaire_product_ids(self.other_tenant), [vreemd.pk])
