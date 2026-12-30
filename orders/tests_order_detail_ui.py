"""Order-detail UI render + query-budget vangnet (COMMIT_1).

De query-budget-test is het N+1-vangnet voor de hele order-detailpagina:
latere commits (bestelregel-detail, betaling, statushistorie) mogen het
budget niet stil laten oplopen. Zie docs/plans/PLAN_ORDER_DETAIL_COHESIE.md.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product

# Query-budget voor een GET op de order-detailpagina (gemeten op COMMIT_1).
# Verhoog dit getal alleen bewust, met een reden in de commit-message.
#
# Tijdslots-edit-flow (COMMIT_8): de teruggebrachte "Afhaalgegevens wijzigen"-
# kaart itereert `pickup_locations` voor de locatie-dropdown. Die queryset stond
# al in de context maar werd door de oude read-only kaart nooit geevalueerd; nu
# kost dat 1 vaste extra query (geen N+1). Daarom 29 -> 30.
# 30 -> 31: de Wijzigingshistorie (AuditLog) op de Logs-tab voegt 1 query toe
# (order_audit_logs, select_related("actor_user"), cap 50 - geen N+1).
# 31 -> 32: de voltooi-herinnering-sidebar-teller (count_for_tenant in
# get_sidebar_counts) draait via de context-processor op elke backoffice-pagina,
# +1 bounded count, geen N+1.
# 32 -> 39 + exact -> plafond: deze telling was order-afhankelijk. 32 gold alleen
# in de volledige suite, warm-gehouden door cross-test gedeelde cache-state (o.a.
# brandkit). COMMIT_1 leegt de Django-cache per test, maar een proces-brede warm-
# state buiten die cache (o.a. de ContentType-cache via AuditLog) maakt de exacte
# telling alsnog 38 (suite, warm) vs 39 (isolatie, koud). Daarom een <=-plafond op
# 39 i.p.v. assertNumQueries: vangt groei, tolereert de +-1 proces-warming. Mirror
# van de zustertest in orders/tests_query_budget.py.
ORDER_DETAIL_QUERY_BUDGET = 39


class OrderDetailRenderTests(MadeFlowTestCase):
    """Render- en query-budget-borging voor de order-detailpagina."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(name="Croissant", tenant=self.tenant)
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            total=Decimal("25.00"),
            is_seen=True,
            fulfilment_type="pickup",
            payment_method="mollie",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("25.00"),
            total_price=Decimal("25.00"),
        )
        self.url = reverse("orders:detail", kwargs={"order_id": self.order.pk})

    def test_order_detail_renders_ok(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)

    def test_order_detail_query_budget(self) -> None:
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(self.url)
        self.assertLessEqual(
            len(ctx),
            ORDER_DETAIL_QUERY_BUDGET,
            f"order_detail render deed {len(ctx)} queries, budget is "
            f"{ORDER_DETAIL_QUERY_BUDGET}. Bij overschrijding: trace via "
            "CaptureQueriesContext en verfijn prefetch/select_related.",
        )
