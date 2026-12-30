"""Query-budget bewakingstest voor order_detail view.

Doel: alarm bij stille query-toename in COMMIT_2/COMMIT_3 of bij latere wijzigingen.
De drempel is een conservatieve upper-bound; verlaag hem als de baseline scherper
in beeld komt (en commit dat als plan-update).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from payments.models import Payment
from products.models import Product

# Conservatieve upper-bound. order_detail doet tenant-lookup, order-fetch met
# select_related + prefetch_related (split_children, payments), status-logs,
# email-delivery-logs, pickup-locations. Gemeten baseline 2026-05-15: 31 queries.
# Bij groei boven dit budget: trace en verfijn de prefetch / verlaag de drempel.
# 35 -> 36: Wijzigingshistorie (AuditLog) op de Logs-tab kost 1 query erbij.
# 36 -> 37: voltooi-herinnering-sidebar-teller (count_for_tenant via
# get_sidebar_counts) op elke backoffice-pagina, +1 bounded count.
# 37 -> 44: deze telling was order-afhankelijk. 37 gold alleen in de volledige
# suite, warm-gehouden door cross-test gedeelde cache-state (o.a. brandkit); in
# isolatie deed deze test altijd 44. COMMIT_1 leegt de cache per test, dus 44 is
# nu de deterministische eerste-request-telling, ongeacht volgorde.
ORDER_DETAIL_QUERY_BUDGET = 44


class OrderDetailQueryBudgetTests(TestCase):
    """Houd het aantal queries van order_detail GET binnen budget."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser_qb", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser_qb", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="QB Klant", email="qb@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="QB Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="QB Brood", sku="QB-001", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("18.50"),
            pickup_date=date(2026, 3, 15),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("9.25"),
            total_price=Decimal("18.50"),
        )
        Payment.objects.create(
            order=self.order,
            amount=Decimal("18.50"),
            status="paid",
            mollie_payment_id="tr_qb_test",
            paid_at=timezone.now(),
        )

    def test_order_detail_get_within_query_budget(self) -> None:
        """GET op order_detail blijft onder de budget-drempel."""
        url = reverse("orders:detail", kwargs={"order_id": self.order.id})

        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(
            len(ctx.captured_queries),
            ORDER_DETAIL_QUERY_BUDGET,
            msg=(
                f"order_detail deed {len(ctx.captured_queries)} queries; "
                f"budget is {ORDER_DETAIL_QUERY_BUDGET}. "
                "Check prefetch_related / select_related of nieuwe N+1."
            ),
        )
