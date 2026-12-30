"""Tenant isolation tests for dashboard, inbox, and context processor queries."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.views.dashboard import get_dashboard_context
from orders.views.inbox import get_inbox_count, get_inbox_items
from payments.models import Payment
from products.models import PriceCategory, Product


class _TwoTenantBase(TestCase):
    """Shared setup: two tenants with orders, user logged in as tenant_a."""

    def setUp(self) -> None:
        super().setUp()
        # Zijbalk-tellers worden sinds COMMIT_3 per tenant gecachet (60s TTL).
        # Deze kale base leegt de cache niet (anders dan MadeFlowTestCase), dus
        # een door een eerdere methode gewarmde teller zou via de context
        # processor in een volgende methode lekken. Leeg 'm expliciet.
        cache.clear()
        self.tenant_a = Tenant.objects.get(pk=1)
        self.tenant_b = Tenant.objects.create(name="Bakkerij B", slug="bakkerij-b", domain="")

        PriceCategory.objects.get_or_create(
            tenant=self.tenant_b,
            slug="retail",
            defaults={"name": "Retail B", "is_active": True},
        )

        self.customer_a = Customer.objects.create(
            tenant=self.tenant_a, name="Klant A", email="a@example.com"
        )
        self.customer_b = Customer.objects.create(
            tenant=self.tenant_b, name="Klant B", email="b@example.com"
        )

        self.location_a = PickupLocation.objects.create(
            tenant=self.tenant_a, name="Winkel A", type="shop", is_active=True
        )
        self.location_b = PickupLocation.objects.create(
            tenant=self.tenant_b, name="Winkel B", type="shop", is_active=True
        )

        self.product = Product.objects.create(name="Brood", is_active=True, tenant=self.tenant_a)

        self.user = User.objects.create_user(username="baker", password="testpass123")
        self.client = Client()
        TenantStaff.objects.create(
            user=self.user, tenant=self.tenant_a, role=TenantStaff.ROLE_OWNER
        )
        self.client.login(username="baker", password="testpass123")

    def _create_order(self, tenant: Tenant, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": tenant,
            "customer": self.customer_a if tenant == self.tenant_a else self.customer_b,
            "pickup_location": self.location_a if tenant == self.tenant_a else self.location_b,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)


class InboxTenantIsolationTest(_TwoTenantBase):
    """get_inbox_items and get_inbox_count only return tenant's orders."""

    def test_new_order_only_own_tenant(self) -> None:
        self._create_order(self.tenant_a, is_seen=False)
        self._create_order(self.tenant_b, is_seen=False)

        items = get_inbox_items(self.tenant_a)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].order.tenant, self.tenant_a)

    def test_schedule_only_own_tenant(self) -> None:
        self._create_order(self.tenant_a, fulfilment_type="delivery", production_date=None)
        self._create_order(self.tenant_b, fulfilment_type="delivery", production_date=None)

        items = get_inbox_items(self.tenant_a)
        schedule = [i for i in items if i.badge_text == "Inplannen"]
        self.assertEqual(len(schedule), 1)

    def test_payment_open_only_own_tenant(self) -> None:
        order_a = self._create_order(self.tenant_a)
        Payment.objects.create(order=order_a, status="failed", amount=Decimal("25.00"))
        order_b = self._create_order(self.tenant_b)
        Payment.objects.create(order=order_b, status="failed", amount=Decimal("25.00"))

        items = get_inbox_items(self.tenant_a)
        payment = [i for i in items if i.badge_text == "Betaling open"]
        self.assertEqual(len(payment), 1)

    def test_invoice_open_only_own_tenant(self) -> None:
        self._create_order(self.tenant_a, invoice_status="open")
        self._create_order(self.tenant_b, invoice_status="open")

        items = get_inbox_items(self.tenant_a)
        invoice = [i for i in items if i.badge_text == "Factuur open"]
        self.assertEqual(len(invoice), 1)

    def test_inbox_count_scoped(self) -> None:
        self._create_order(self.tenant_a, is_seen=False)
        self._create_order(self.tenant_b, is_seen=False)
        self._create_order(self.tenant_b, invoice_status="open")

        self.assertEqual(get_inbox_count(self.tenant_a), 1)
        self.assertEqual(get_inbox_count(self.tenant_b), 2)


class DashboardTenantIsolationTest(_TwoTenantBase):
    """get_dashboard_context only returns tenant's data."""

    def test_revenue_scoped(self) -> None:
        self._create_order(self.tenant_a, total=Decimal("100.00"))
        self._create_order(self.tenant_b, total=Decimal("200.00"))

        ctx = get_dashboard_context(self.tenant_a)
        self.assertEqual(ctx["revenue_this_week"], Decimal("100.00"))

    def test_order_count_scoped(self) -> None:
        self._create_order(self.tenant_a)
        self._create_order(self.tenant_b)
        self._create_order(self.tenant_b)

        ctx = get_dashboard_context(self.tenant_a)
        self.assertEqual(ctx["orders_today"], 1)

    def test_outstanding_scoped(self) -> None:
        from datetime import timedelta

        from orders.models import Invoice

        today = timezone.localdate()
        Invoice.objects.create(
            tenant=self.tenant_a,
            invoice_number="MF-TA-0001",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("50.00"),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal("50.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Invoice.objects.create(
            tenant=self.tenant_b,
            invoice_number="MF-TB-0001",
            invoice_date=today,
            due_date=today + timedelta(days=30),
            total_excl_vat=Decimal("999.00"),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal("999.00"),
            is_paid=False,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )

        ctx = get_dashboard_context(self.tenant_a)
        self.assertEqual(ctx["outstanding_amount"], Decimal("50.00"))
        self.assertEqual(ctx["outstanding_invoices"], 1)

    def test_new_orders_scoped(self) -> None:
        self._create_order(self.tenant_a, is_seen=False)
        self._create_order(self.tenant_b, is_seen=False)

        ctx = get_dashboard_context(self.tenant_a)
        self.assertEqual(ctx["new_orders_count"], 1)

    def test_product_count_scoped(self) -> None:
        order_a = self._create_order(self.tenant_a)
        OrderLine.objects.create(
            order=order_a,
            product=self.product,
            quantity=5,
            unit_price=Decimal("3.00"),
            total_price=Decimal("15.00"),
        )

        product_b = Product.objects.create(name="Cake", is_active=True, tenant=self.tenant_b)
        order_b = self._create_order(self.tenant_b)
        OrderLine.objects.create(
            order=order_b,
            product=product_b,
            quantity=99,
            unit_price=Decimal("3.00"),
            total_price=Decimal("297.00"),
        )

        ctx = get_dashboard_context(self.tenant_a)
        self.assertEqual(ctx["products_today"], 5)

    def test_action_items_scoped(self) -> None:
        self._create_order(self.tenant_a, fulfilment_type="delivery", production_date=None)
        self._create_order(self.tenant_b, fulfilment_type="delivery", production_date=None)

        ctx = get_dashboard_context(self.tenant_a)
        self.assertEqual(ctx["action_schedule_count"], 1)


class ContextProcessorTenantTest(_TwoTenantBase):
    """Sidebar badges are tenant-scoped via HTTP request."""

    def test_sidebar_orders_open_scoped_via_request(self) -> None:
        self._create_order(self.tenant_a, status="processing")
        self._create_order(self.tenant_b, status="processing")
        self._create_order(self.tenant_b, status="processing")

        response = self.client.get(reverse("orders:dashboard"), follow=True)
        self.assertEqual(response.context["sidebar_orders_open"], 1)

    def test_sidebar_admin_tasks_scoped_via_request(self) -> None:
        for tenant, nummer in ((self.tenant_a, "MF-A-1"), (self.tenant_b, "MF-B-1")):
            Invoice.objects.create(
                tenant=tenant,
                invoice_number=nummer,
                invoice_date=date(2026, 11, 1),
                due_date=date(2026, 11, 15),
                total_excl_vat=Decimal("25.00"),
                total_vat=Decimal("0.00"),
                total_incl_vat=Decimal("25.00"),
                sent_at=timezone.now(),
            )

        response = self.client.get(reverse("orders:dashboard"), follow=True)
        self.assertEqual(response.context["sidebar_admin_tasks"], 1)


class BetaaldeFactuurNietOpenTest(_TwoTenantBase):
    """Regressie factuurteller (15 dec 2026): ``invoice_status`` blijft "" na betaling,
    dus een order met een betaalde factuur mag nergens als "factuur open" tellen."""

    def _rekening_order(self, is_paid: bool, nummer: str) -> Order:
        factuur = Invoice.objects.create(
            tenant=self.tenant_a,
            invoice_number=nummer,
            invoice_date=date(2026, 11, 1),
            due_date=date(2026, 11, 15),
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("25.00"),
            is_paid=is_paid,
        )
        return self._create_order(
            self.tenant_a,
            status="completed",
            payment_method="on_account",
            invoice_status="",
            invoice=factuur,
        )

    def test_inbox_telt_order_met_betaalde_factuur_niet(self) -> None:
        self._rekening_order(True, "MF-INB-1")
        self.assertEqual(get_inbox_count(self.tenant_a), 0)
        self.assertEqual(get_inbox_items(self.tenant_a), [])
        self._rekening_order(False, "MF-INB-2")
        self.assertEqual(get_inbox_count(self.tenant_a), 1)
        self.assertEqual(len(get_inbox_items(self.tenant_a)), 1)

    def test_bestellijst_actie_nodig_sluit_betaalde_factuur_uit(self) -> None:
        from orders.services.order_list_context import _action_orders

        betaald = self._rekening_order(True, "MF-INB-3")
        open_order = self._rekening_order(False, "MF-INB-4")
        orders, _ = _action_orders(
            Order.objects.all(),
            tenant=self.tenant_a,
            action_filter="action_required",
            per_post_step="",
        )
        self.assertEqual(set(orders.values_list("pk", flat=True)), {open_order.pk})
        self.assertNotIn(betaald.pk, orders.values_list("pk", flat=True))

    def test_klantenlijst_uitstaand_telt_betaalde_factuur_niet(self) -> None:
        from accounts.models import CustomerAccount

        gebruiker = User.objects.create_user(username="rekeningklant", password="x")  # noqa: S106
        account = CustomerAccount.objects.create(
            user=gebruiker, customer=self.customer_a, tenant=self.tenant_a, is_active=True
        )
        self._rekening_order(True, "MF-INB-5")  # 25,00 maar betaald
        self._rekening_order(False, "MF-INB-6")  # 25,00 open
        lijst = self.client.get(reverse("accounts:account_list_api")).json()
        rij = next(i for i in lijst["items"] if i["id"] == account.pk)
        self.assertEqual(Decimal(str(rij["outstanding_amount"])), Decimal("25.00"))
        detail = self.client.get(reverse("accounts:account_detail_api", args=[account.pk])).json()
        self.assertEqual(Decimal(str(detail["outstanding_amount"])), Decimal("25.00"))


class DashboardViewTenantTest(_TwoTenantBase):
    """Dashboard HTTP endpoints respect tenant scoping."""

    def test_dashboard_new_orders_partial_scoped(self) -> None:
        self._create_order(self.tenant_a, is_seen=False)
        self._create_order(self.tenant_b, is_seen=False)

        url = reverse("orders:dashboard_new_orders_partial")
        response = self.client.get(url)
        content = response.content.decode()
        self.assertIn('data-count="1"', content)

    def test_dashboard_action_required_partial_scoped(self) -> None:
        self._create_order(self.tenant_a, fulfilment_type="delivery", production_date=None)
        self._create_order(self.tenant_b, fulfilment_type="delivery", production_date=None)
        self._create_order(self.tenant_b, invoice_status="open")

        url = reverse("orders:dashboard_action_required_partial")
        response = self.client.get(url)
        content = response.content.decode()
        # Only tenant_a's action item
        self.assertIn('data-count="1"', content)
