"""Opslag voor retour per post: tenant-isolatie en constraints (COMMIT_24)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine, Retour, RetourCode, RetourRegel
from products.models import Product


class RetourModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Koffie", is_active=True, vat_category=self.vat_laag
        )
        self.order = self._order(self.tenant)
        self.regel = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=3,
            unit_price=Decimal("5"),
            total_price=Decimal("15"),
        )
        self.retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, reden="Te veel besteld"
        )

    def _order(self, tenant: Tenant) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=self.customer if tenant == self.tenant else self.other_customer,
            order_date=timezone.now(),
            total=Decimal("15"),
            fulfilment_type="delivery",
        )

    def _code(self, tenant: Tenant, order: Order, digest: str = "a" * 64) -> RetourCode:
        return RetourCode.objects.create(
            tenant=tenant,
            order=order,
            code_digest=digest,
            geldig_tot=timezone.now() + timedelta(days=30),
        )

    def test_tenant_isolatie(self) -> None:
        RetourRegel.objects.create(retour=self.retour, orderregel=self.regel, aantal=1)
        self._code(self.tenant, self.order)
        self.assertEqual(Retour.objects.for_tenant(self.other_tenant).count(), 0)
        self.assertEqual(RetourCode.objects.for_tenant(self.other_tenant).count(), 0)
        self.assertEqual(RetourRegel.objects.filter(retour__tenant=self.other_tenant).count(), 0)
        self.assertEqual(Retour.objects.for_tenant(self.tenant).count(), 1)

    def test_aantal_nul_geweigerd(self) -> None:
        with transaction.atomic(), self.assertRaises(IntegrityError):
            RetourRegel.objects.create(retour=self.retour, orderregel=self.regel, aantal=0)

    def test_dubbele_regel_geweigerd(self) -> None:
        RetourRegel.objects.create(retour=self.retour, orderregel=self.regel, aantal=1)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            RetourRegel.objects.create(retour=self.retour, orderregel=self.regel, aantal=2)

    def test_digest_uniek_per_tenant(self) -> None:
        self._code(self.tenant, self.order)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            self._code(self.tenant, self.order)
        self._code(self.other_tenant, self._order(self.other_tenant))  # andere tenant mag

    def test_geen_leesbare_code(self) -> None:
        velden = {f.name for f in RetourCode._meta.get_fields()}
        self.assertNotIn("code", velden)
        self.assertIn("code_digest", velden)

    def test_clean_weigert_vreemde_order_en_regel(self) -> None:
        vreemd = self._order(self.other_tenant)
        with self.assertRaises(ValidationError):
            Retour(tenant=self.tenant, order=vreemd).clean()
        andere_order = self._order(self.tenant)
        andere_regel = OrderLine.objects.create(
            order=andere_order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("5"),
            total_price=Decimal("5"),
        )
        with self.assertRaises(ValidationError):
            RetourRegel(retour=self.retour, orderregel=andere_regel, aantal=1).clean()
        with self.assertRaises(ValidationError):
            RetourCode(
                tenant=self.tenant, order=vreemd, code_digest="b" * 64, geldig_tot=timezone.now()
            ).clean()

    def test_retourneerbaar_default_aan(self) -> None:
        self.assertTrue(self.product.retourneerbaar)
