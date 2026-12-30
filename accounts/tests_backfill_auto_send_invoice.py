"""Tests voor de 0014_backfill_auto_send_invoice data-migratie.

Gedrag-behoudend: actieve on_account-klanten van tenants met
``auto_send_invoices=True`` krijgen ``auto_send_invoice=True``, zodat het
auto-versturen niet stilvalt zodra de cron de per-klant-vlag gaat eisen.
Dekt: tenant aan/uit, niet-on_account, inactief, tenant-isolatie, demo-skip
en idempotentie. De migratie-forward wordt direct aangeroepen tegen de
live model-registry (geen migration-executor-lib in de repo).
"""

from __future__ import annotations

from importlib import import_module

from django.apps import apps as global_apps
from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer

_migration = import_module("accounts.migrations.0014_backfill_auto_send_invoice")
backfill_auto_send_invoice = _migration.backfill_auto_send_invoice


class BackfillAutoSendInvoiceTests(TwoTenantTestCase):
    def _make_account(
        self,
        *,
        tenant: Tenant,
        username: str,
        is_active: bool = True,
        allows_on_account: bool = True,
        auto_send_invoice: bool = False,
    ) -> CustomerAccount:
        user = User.objects.create_user(username=username, password="test1234")
        price_category = self.price_category if tenant == self.tenant else self.other_price_category
        customer = Customer.objects.create(
            tenant=tenant,
            name=f"Klant {username}",
            email=f"{username}@example.com",
            price_category=price_category,
        )
        return CustomerAccount.objects.create(
            user=user,
            customer=customer,
            tenant=tenant,
            is_active=is_active,
            allows_on_account=allows_on_account,
            auto_send_invoice=auto_send_invoice,
        )

    def _run(self) -> int:
        return int(backfill_auto_send_invoice(global_apps, None))

    def _enable(self, tenant: Tenant) -> None:
        tenant.auto_send_invoices = True
        tenant.save(update_fields=["auto_send_invoices"])

    def test_active_on_account_account_of_enabled_tenant_becomes_true(self) -> None:
        self._enable(self.tenant)
        account = self._make_account(tenant=self.tenant, username="enabled")

        self._run()

        account.refresh_from_db()
        self.assertTrue(account.auto_send_invoice)

    def test_account_of_disabled_tenant_stays_false(self) -> None:
        # tenant.auto_send_invoices blijft default False
        account = self._make_account(tenant=self.tenant, username="disabled")

        self._run()

        account.refresh_from_db()
        self.assertFalse(account.auto_send_invoice)

    def test_non_on_account_account_stays_false(self) -> None:
        self._enable(self.tenant)
        account = self._make_account(
            tenant=self.tenant, username="noaccount", allows_on_account=False
        )

        self._run()

        account.refresh_from_db()
        self.assertFalse(account.auto_send_invoice)

    def test_inactive_account_stays_false(self) -> None:
        self._enable(self.tenant)
        account = self._make_account(tenant=self.tenant, username="inactive", is_active=False)

        self._run()

        account.refresh_from_db()
        self.assertFalse(account.auto_send_invoice)

    def test_tenant_isolation(self) -> None:
        """Tenant B's klant mag niet meeliften op tenant A's auto-send-vlag."""
        self._enable(self.tenant)  # tenant A aan, tenant B (other) blijft uit
        acc_a = self._make_account(tenant=self.tenant, username="tenant_a")
        acc_b = self._make_account(tenant=self.other_tenant, username="tenant_b")

        self._run()

        acc_a.refresh_from_db()
        acc_b.refresh_from_db()
        self.assertTrue(acc_a.auto_send_invoice)
        self.assertFalse(acc_b.auto_send_invoice)

    def test_demo_tenant_skipped(self) -> None:
        self.tenant.auto_send_invoices = True
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["auto_send_invoices", "is_demo"])
        account = self._make_account(tenant=self.tenant, username="demo")

        self._run()

        account.refresh_from_db()
        self.assertFalse(account.auto_send_invoice)

    def test_idempotent(self) -> None:
        self._enable(self.tenant)
        account = self._make_account(tenant=self.tenant, username="idempotent")

        first = self._run()
        second = self._run()

        account.refresh_from_db()
        self.assertEqual(first, 1)
        self.assertEqual(second, 0)
        self.assertTrue(account.auto_send_invoice)
