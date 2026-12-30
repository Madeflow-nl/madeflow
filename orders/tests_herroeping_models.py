"""Opslag voor de herroeping: tenant-isolatie en constraints (herroepingsknop COMMIT_01)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import (
    Herroeping,
    HerroepingBron,
    HerroepingRegel,
    Order,
    OrderLine,
    Retour,
)
from products.models import Product


class HerroepingModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Deegschraper", is_active=True, vat_category=self.vat_laag
        )
        self.order = self._order(self.tenant)
        self.regel = self._regel(self.order)
        self.herroeping = Herroeping.objects.create(
            tenant=self.tenant, order=self.order, naam="Klant", email="Klant@Example.nl "
        )

    def _order(self, tenant: Tenant) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=self.customer if tenant == self.tenant else self.other_customer,
            order_date=timezone.now(),
            total=Decimal("13"),
            fulfilment_type="delivery",
        )

    def _regel(self, order: Order) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("6.50"),
            total_price=Decimal("13"),
        )

    def test_standaardwaarden(self) -> None:
        h = self.herroeping
        self.assertIsNotNone(h.ontvangen_op)
        self.assertEqual(h.bron, HerroepingBron.HERROEPKNOP)
        self.assertFalse(h.hele_bestelling)
        self.assertIsNone(h.bevestiging_verstuurd_op)
        self.assertEqual(h.bevestiging_message_id, "")
        self.assertIsNone(h.verwerkt_op)
        self.assertIsNone(h.retour)

    def test_tenant_isolatie(self) -> None:
        HerroepingRegel.objects.create(herroeping=self.herroeping, orderregel=self.regel, aantal=1)
        self.assertEqual(Herroeping.objects.for_tenant(self.other_tenant).count(), 0)
        self.assertEqual(Herroeping.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(
            HerroepingRegel.objects.filter(herroeping__tenant=self.other_tenant).count(), 0
        )

    def test_aantal_nul_geweigerd(self) -> None:
        with transaction.atomic(), self.assertRaises(IntegrityError):
            HerroepingRegel.objects.create(
                herroeping=self.herroeping, orderregel=self.regel, aantal=0
            )

    def test_dubbele_regel_geweigerd(self) -> None:
        HerroepingRegel.objects.create(herroeping=self.herroeping, orderregel=self.regel, aantal=1)
        with transaction.atomic(), self.assertRaises(IntegrityError):
            HerroepingRegel.objects.create(
                herroeping=self.herroeping, orderregel=self.regel, aantal=1
            )

    def test_clean_weigert_order_van_andere_bakker(self) -> None:
        vreemd = self._order(self.other_tenant)
        with self.assertRaises(ValidationError):
            Herroeping(tenant=self.tenant, order=vreemd, naam="X", email="x@x.nl").clean()

    def test_clean_weigert_regel_van_andere_order(self) -> None:
        andere_regel = self._regel(self._order(self.tenant))
        with self.assertRaises(ValidationError):
            HerroepingRegel(herroeping=self.herroeping, orderregel=andere_regel, aantal=1).clean()
        HerroepingRegel(herroeping=self.herroeping, orderregel=self.regel, aantal=1).clean()

    def test_clean_weigert_retour_van_andere_order(self) -> None:
        vreemde_retour = Retour.objects.create(tenant=self.tenant, order=self._order(self.tenant))
        self.herroeping.retour = vreemde_retour
        with self.assertRaises(ValidationError):
            self.herroeping.clean()
        self.herroeping.retour = Retour.objects.create(tenant=self.tenant, order=self.order)
        self.herroeping.clean()

    def test_retour_beschermd_zolang_herroeping_ernaar_wijst(self) -> None:
        retour = Retour.objects.create(tenant=self.tenant, order=self.order)
        self.herroeping.retour = retour
        self.herroeping.save(update_fields=["retour"])
        with transaction.atomic(), self.assertRaises(IntegrityError):
            retour.delete()
