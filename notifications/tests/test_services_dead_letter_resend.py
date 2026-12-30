"""Tests voor de dead-letter-resend (service + endpoint, COMMIT_5a).

De regel die de tests uitspreken: een niet-verzonden mail gaat opnieuw de wachtrij
in (re-enqueue, niet de oude directe send), idempotency-safe (stale sleutel gewist,
`resolved_at` gezet zodat een tweede klik weigert), en fail-closed bij een al
opgeloste rij, een geannuleerde order of een afgemelde ontvanger - per tenant.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from core.constants import ORDER_STATUS_CANCELLED, ORDER_STATUS_PROCESSING
from core.models import ActivityLog, Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from notifications.models import FailedOutboundEmail
from notifications.services.dead_letter_resend import (
    DeadLetterResendNotAllowed,
    resend_block_reason,
    resend_dead_letter,
)
from orders.models import Order
from orders.models.location import PickupLocation

_RESOLVED_AT = datetime(2026, 6, 13, 9, 0, tzinfo=UTC)


class DeadLetterResendServiceTests(MadeFlowTestCase):
    def _make_dead_letter(self, **over: Any) -> FailedOutboundEmail:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "mail_type": "ready_for_pickup",
            "recipient": "klant@example.nl",
            "context_ids": {},
            "idempotency_key": "ready-for-pickup:1",
            "failure_reason": "MailgunPermanent: 400",
        }
        defaults.update(over)
        return FailedOutboundEmail.objects.create(**defaults)

    def _make_order(self, status: str = ORDER_STATUS_PROCESSING) -> Order:
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 6, 14),
            pickup_location=location,
            status=status,
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )

    @patch("notifications.services.dead_letter_resend.enqueue")
    @patch("notifications.services.dead_letter_resend.clear_idempotency_claim")
    def test_resend_reenqueuet_wist_sleutel_en_zet_resolved(
        self, mock_clear: Any, mock_enqueue: Any
    ) -> None:
        failed = self._make_dead_letter(idempotency_key="ready-for-pickup:42")
        resend_dead_letter(failed, actor=self.user)

        mock_clear.assert_called_once_with(failed.tenant_id, "ready-for-pickup:42")
        mock_enqueue.assert_called_once_with(
            tenant_id=failed.tenant_id,
            mail_type="ready_for_pickup",
            recipient="klant@example.nl",
            context_ids={},
            idempotency_key="ready-for-pickup:42",
            # Oude payload zonder referentie: geen vastgelegde mailcontext (COMMIT_71).
            communication_context=None,
        )
        failed.refresh_from_db()
        self.assertIsNotNone(failed.resolved_at)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="mail_dead_letter_resent"
            ).exists()
        )

    @patch("notifications.services.dead_letter_resend.enqueue")
    @patch("notifications.services.dead_letter_resend.clear_idempotency_claim")
    def test_al_opgeloste_rij_weigert_zonder_reenqueue(
        self, mock_clear: Any, mock_enqueue: Any
    ) -> None:
        failed = self._make_dead_letter(resolved_at=_RESOLVED_AT)
        with self.assertRaises(DeadLetterResendNotAllowed):
            resend_dead_letter(failed, actor=self.user)
        mock_enqueue.assert_not_called()
        mock_clear.assert_not_called()

    def test_resend_block_reason_geannuleerde_order(self) -> None:
        order = self._make_order(status=ORDER_STATUS_CANCELLED)
        failed = self._make_dead_letter(context_ids={"order_id": order.pk})
        self.assertIn("geannuleerd", (resend_block_reason(failed) or "").lower())

    def test_resend_block_reason_afgemelde_ontvanger(self) -> None:
        self.customer.review_request_enabled = False
        self.customer.save()
        order = self._make_order()
        failed = self._make_dead_letter(
            mail_type="review_rating", context_ids={"order_id": order.pk}
        )
        self.assertIn("afgemeld", (resend_block_reason(failed) or "").lower())

    def test_resend_block_reason_none_als_mag(self) -> None:
        failed = self._make_dead_letter()
        self.assertIsNone(resend_block_reason(failed))


class DeadLetterResendEndpointTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.failed = FailedOutboundEmail.objects.create(
            tenant=self.tenant,
            mail_type="ready_for_pickup",
            recipient="klant@example.nl",
            context_ids={},
            idempotency_key="ready-for-pickup:99",
            failure_reason="MailgunPermanent: 400",
        )

    def _url(self, failed_id: int) -> str:
        return reverse("api_resend_dead_letter", args=[failed_id])

    @patch("notifications.services.dead_letter_resend.enqueue")
    @patch("notifications.services.dead_letter_resend.clear_idempotency_claim")
    def test_endpoint_happy_200_zet_resolved(self, mock_clear: Any, mock_enqueue: Any) -> None:
        resp = self.client.post(self._url(self.failed.pk))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["status"], "ok")
        mock_enqueue.assert_called_once()
        self.failed.refresh_from_db()
        self.assertIsNotNone(self.failed.resolved_at)

    @patch("notifications.services.dead_letter_resend.enqueue")
    @patch("notifications.services.dead_letter_resend.clear_idempotency_claim")
    def test_endpoint_andere_tenant_404(self, mock_clear: Any, mock_enqueue: Any) -> None:
        other = Tenant.objects.create(name="Ander", slug="ander-dl", domain="ander.example.com")
        other_failed = FailedOutboundEmail.objects.create(
            tenant=other,
            mail_type="ready_for_pickup",
            recipient="b@example.nl",
            context_ids={},
            idempotency_key="ready-for-pickup:b",
            failure_reason="x",
        )
        resp = self.client.post(self._url(other_failed.pk))
        self.assertEqual(resp.status_code, 404)
        mock_enqueue.assert_not_called()

    @patch("notifications.services.dead_letter_resend.enqueue")
    @patch("notifications.services.dead_letter_resend.clear_idempotency_claim")
    def test_endpoint_al_opgelost_400(self, mock_clear: Any, mock_enqueue: Any) -> None:
        self.failed.resolved_at = _RESOLVED_AT
        self.failed.save(update_fields=["resolved_at"])
        resp = self.client.post(self._url(self.failed.pk))
        self.assertEqual(resp.status_code, 400)
        mock_enqueue.assert_not_called()

    @patch("notifications.services.dead_letter_resend.enqueue")
    @patch("notifications.services.dead_letter_resend.clear_idempotency_claim")
    def test_endpoint_lage_rol_403(self, mock_clear: Any, mock_enqueue: Any) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_CASHIER
        )
        resp = self.client.post(self._url(self.failed.pk))
        self.assertEqual(resp.status_code, 403)
        mock_enqueue.assert_not_called()
