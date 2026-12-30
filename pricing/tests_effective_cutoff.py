"""Tests voor get_effective_cutoff() cascade-resolutie (COMMIT_3).

Twee cascade-dieptes:
- order_cutoff_days: account override -> price_category -> tenant.
- cutoff_time: price_category -> tenant (GEEN account-laag).
"""

from __future__ import annotations

from datetime import time

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from pricing.services import get_effective_cutoff


class GetEffectiveCutoffTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        # Tenant-defaults als onderste cascade-laag.
        self.tenant.cutoff_time = time(6, 30)
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )

    def test_order_cutoff_days_account_wins(self) -> None:
        self.price_category.order_cutoff_days = 3
        self.account.order_cutoff_days_override = 5
        result = get_effective_cutoff(self.tenant, self.price_category, self.account)
        self.assertEqual(result.order_cutoff_days, 5)

    def test_order_cutoff_days_category_when_no_account_override(self) -> None:
        self.price_category.order_cutoff_days = 3
        self.account.order_cutoff_days_override = None
        result = get_effective_cutoff(self.tenant, self.price_category, self.account)
        self.assertEqual(result.order_cutoff_days, 3)

    def test_order_cutoff_days_tenant_fallback(self) -> None:
        self.price_category.order_cutoff_days = None
        result = get_effective_cutoff(self.tenant, self.price_category, None)
        self.assertEqual(result.order_cutoff_days, 1)

    def test_cutoff_time_category_over_tenant(self) -> None:
        self.price_category.cutoff_time = time(18, 0)
        result = get_effective_cutoff(self.tenant, self.price_category, self.account)
        self.assertEqual(result.cutoff_time, time(18, 0))

    def test_cutoff_time_has_no_account_layer(self) -> None:
        """Account heeft geen cutoff_time-override; alleen klantgroep telt boven tenant."""
        self.price_category.cutoff_time = None
        self.account.order_cutoff_days_override = 5  # raakt cutoff_time niet
        result = get_effective_cutoff(self.tenant, self.price_category, self.account)
        self.assertEqual(result.cutoff_time, time(6, 30))  # tenant-fallback

    def test_none_fallback_per_field(self) -> None:
        """Tenant zonder cutoff_time -> cutoff_time None; order_cutoff_days blijft tenant-int."""
        self.tenant.cutoff_time = None
        result = get_effective_cutoff(self.tenant)
        self.assertIsNone(result.cutoff_time)
        self.assertEqual(result.order_cutoff_days, 1)

    def test_tenant_only_no_category_no_account(self) -> None:
        """Misbruik-scenario: zonder price_category en account valt alles terug op tenant."""
        result = get_effective_cutoff(self.tenant)
        self.assertEqual(result.cutoff_time, time(6, 30))
        self.assertEqual(result.order_cutoff_days, 1)

    def test_pure_no_queries(self) -> None:
        """Pure functie: geen DB-queries als alle objecten al geladen zijn."""
        self.price_category.order_cutoff_days = 3
        self.price_category.cutoff_time = time(18, 0)
        self.account.order_cutoff_days_override = 5
        with self.assertNumQueries(0):
            get_effective_cutoff(self.tenant, self.price_category, self.account)
