"""Tests voor invoice_reconciliation: factureerbare orders buiten de auto-facturatie.

FrozenTimeMixin pint vandaag op 2026-05-06; de strand-drempel (35 dagen) ligt dan op
2026-04-01. TwoTenantTestCase dekt de tenant-isolatie.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.contrib.auth.models import User
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from orders.services.invoice_reconciliation import (
    count_stranded_billable,
    stranded_billable_orders,
)


class StrandedBillableTests(FrozenTimeMixin, TwoTenantTestCase):
    """billable()-orders die nooit door de cron worden opgepakt of te lang hangen."""

    def _billable_order(
        self,
        *,
        pickup_date: date,
        customer: Customer | None = None,
        tenant: Tenant | None = None,
    ) -> Order:
        return Order.objects.create(
            tenant=tenant or self.tenant,
            customer=customer or self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.make_aware(datetime(2026, 1, 1, 12, 0)),
            pickup_date=pickup_date,
            total=Decimal("25.00"),
        )

    def _active_account(self, customer: Customer, tenant: Tenant | None = None) -> CustomerAccount:
        user = User.objects.create_user(username=f"acc-{customer.pk}", password="x")
        return CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=tenant or self.tenant,
            is_active=True,
            allows_on_account=True,
            invoice_frequency="weekly",
            next_invoice_date=date(2026, 5, 6),
        )

    def test_orphan_without_account_is_stranded(self) -> None:
        """Recente order, maar de klant heeft geen actief account -> de cron pakt 'm nooit op."""
        self._billable_order(pickup_date=date(2026, 5, 1))  # recent, geen account
        self.assertEqual(count_stranded_billable(self.tenant), 1)

    def test_too_old_with_account_is_stranded(self) -> None:
        """Klant heeft een actief account, maar de order is ouder dan de drempel."""
        self._active_account(self.customer)
        self._billable_order(pickup_date=date(2026, 1, 1))  # ruim > 35 dagen
        self.assertEqual(count_stranded_billable(self.tenant), 1)

    def test_recent_with_account_not_stranded(self) -> None:
        """Recente order + actief account -> alles in orde, geen signaal."""
        self._active_account(self.customer)
        self._billable_order(pickup_date=date(2026, 5, 1))
        self.assertEqual(count_stranded_billable(self.tenant), 0)

    def test_stranded_queryset_contains_the_order(self) -> None:
        """De queryset-variant levert de concrete gestrande order (niet alleen een telling)."""
        order = self._billable_order(pickup_date=date(2026, 5, 1))  # wees, geen account
        stranded = stranded_billable_orders(self.tenant)
        self.assertIn(order, stranded)

    def test_tenant_isolation(self) -> None:
        """Een wees bij tenant B telt niet mee in het signaal van tenant A."""
        self._billable_order(
            pickup_date=date(2026, 5, 1),
            customer=self.other_customer,
            tenant=self.other_tenant,
        )
        self.assertEqual(count_stranded_billable(self.tenant), 0)
        self.assertEqual(count_stranded_billable(self.other_tenant), 1)
