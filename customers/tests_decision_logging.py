"""Tests voor de beslispunt-logging in customers (COMMIT_6 observability).

Borgt dat gekozen weigeringen/fallbacks een info-logregel krijgen ZONDER de
uitkomst te veranderen, en dat de happy-path stil blijft. Twee representatieve
punten: verwijdering geweigerd (delete-API) en stil-genegeerd datumfilter
(detail-service).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.services.customer_detail import _resolve_period_filter
from orders.models import Order


class CustomerDeleteBlockedLoggingTests(MadeFlowTestCase):
    """customer_delete_api logt waarom een verwijdering geweigerd wordt."""

    def test_delete_blocked_is_logged(self) -> None:
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        url = reverse("customers:customer_delete_api", args=[self.customer.id])
        with self.assertLogs("customers.views.api", level="INFO") as cm:
            resp = self.client.post(url)
        # Uitkomst ongewijzigd: 409, klant niet verwijderd.
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(Order.objects.filter(customer=self.customer).exists())
        self.assertTrue(any("customer_delete_blocked" in line for line in cm.output))


class PeriodFilterFallbackLoggingTests(MadeFlowTestCase):
    """_resolve_period_filter logt als een aangepaste datum stil terugvalt."""

    def test_invalid_custom_date_logs_fallback(self) -> None:
        query = {"period": "aangepast", "start_date": "niet-een-datum"}
        with self.assertLogs("customers.services.customer_detail", level="INFO") as cm:
            period, _start, _end = _resolve_period_filter(
                query, today=date(2026, 6, 12), customer=self.customer
            )
        # Uitkomst ongewijzigd: stille fallback naar "alles".
        self.assertEqual(period, "alles")
        self.assertTrue(any("customer_period_filter_fallback" in line for line in cm.output))

    def test_valid_custom_date_logs_nothing(self) -> None:
        query = {"period": "aangepast", "start_date": "2026-06-01", "end_date": "2026-06-10"}
        with self.assertNoLogs("customers.services.customer_detail", level="INFO"):
            period, _start, _end = _resolve_period_filter(
                query, today=date(2026, 6, 12), customer=self.customer
            )
        self.assertEqual(period, "aangepast")
