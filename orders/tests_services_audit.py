"""Service-tests voor de audit-helpers (orders/services/audit.py)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.models.audit_log import ActorType, AuditLog
from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.audit import log_kassa_cash_refund


class LogKassaCashRefundTests(MadeFlowTestCase):
    """COMMIT_4: audit-regel voor een contant-terug aan de balie."""

    def test_logs_amount_and_idempotency_key(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            total=Decimal("6.00"),
        )
        log_kassa_cash_refund(
            order,
            bedrag=Decimal("4.00"),
            idempotency_key="key-123",
            actor_user=self.user,
            actor_type=ActorType.STAFF,
        )
        entry = AuditLog.objects.for_tenant(self.tenant).filter(action="kassa_cash_refund").first()
        self.assertIsNotNone(entry)
        assert entry is not None  # mypy
        self.assertEqual(entry.field_changes["bedrag"], "4.00")
        self.assertEqual(entry.field_changes["idempotency_key"], "key-123")
