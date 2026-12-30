"""Tests voor de kassa-audit-helpers (observability COMMIT_8b).

Borgt dat log_kassa_sale + log_kassa_pickup_settle een AuditLog-entry schrijven
voor de twee kern-kassa-acties (toonbankverkoop + afhaal-afrekenen), zodat ze in
het support-snapshot verschijnen (net als retour en upsell).
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.audit import log_kassa_pickup_settle, log_kassa_sale


class KassaAuditHelperTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            fulfilment_type="counter",
            created_via="kassa",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    def test_log_kassa_sale_writes_audit(self) -> None:
        log_kassa_sale(self.order, total=self.order.total, payment_method="contant")
        entry = AuditLog.objects.filter(action="kassa_sale", target_id=self.order.pk).first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.field_changes["payment_method"], "contant")
        self.assertEqual(entry.field_changes["total"], "10.00")

    def test_log_kassa_pickup_settle_writes_audit(self) -> None:
        log_kassa_pickup_settle(
            self.order, kassa_action="settle_and_pickup", method="pin", total=self.order.total
        )
        entry = AuditLog.objects.filter(
            action="kassa_pickup_settle", target_id=self.order.pk
        ).first()
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertEqual(entry.field_changes["kassa_action"], "settle_and_pickup")
        self.assertEqual(entry.field_changes["method"], "pin")
