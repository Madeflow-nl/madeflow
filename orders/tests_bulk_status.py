"""Tests for orders.views.bulk_status_api.BulkStatusView."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderStatusLog, PickupLocation


class BulkStatusAPITests(MadeFlowTestCase):
    """Tests for POST /orders/api/bulk-status/."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.url = reverse("orders:bulk_status_api")

    def _create_order(self, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location,
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
            # Vooraf betaald: afronden vraagt dan geen afrekenkeuze.
            "payment_method": "mollie",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def _post(self, data: dict[str, Any]) -> Any:
        return self.client.post(
            self.url,
            data=json.dumps(data),
            content_type="application/json",
        )

    # --- Actie "klaar" ---

    def test_klaar_pickup_order_becomes_ready_pickup(self) -> None:
        order = self._create_order(fulfilment_type="pickup")
        resp = self._post({"order_ids": [order.pk], "action": "klaar"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["updated"], 1)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_klaar_meldt_post_als_ingepakt_en_horeca_als_klaar(self) -> None:
        post = self._create_order(fulfilment_type="delivery", shipping_method="pakket")
        horeca = self._create_order(fulfilment_type="delivery")
        resp = self._post({"order_ids": [post.pk, horeca.pk], "action": "klaar"})
        data = resp.json()
        self.assertEqual(data["updated"], 2)
        self.assertEqual(data["ingepakt"], 1)
        self.assertEqual(data["errors"], [])
        post.refresh_from_db()
        horeca.refresh_from_db()
        self.assertEqual(post.status, "processing")
        self.assertIsNotNone(post.ingepakt_op)
        self.assertEqual(horeca.status, "ready_shipping")

    def test_verzenden_rondt_een_post_bestelling_niet_af(self) -> None:
        post = self._create_order(
            fulfilment_type="delivery", shipping_method="pakket", status="ready_shipping"
        )
        data = self._post({"order_ids": [post.pk], "action": "verzenden"}).json()
        self.assertEqual(data["updated"], 0)
        post.refresh_from_db()
        self.assertEqual(post.status, "ready_shipping")

    def test_klaar_delivery_order_becomes_ready_shipping(self) -> None:
        order = self._create_order(fulfilment_type="delivery")
        resp = self._post({"order_ids": [order.pk], "action": "klaar"})
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_shipping")

    def test_klaar_counter_order_becomes_ready_pickup(self) -> None:
        order = self._create_order(fulfilment_type="counter")
        resp = self._post({"order_ids": [order.pk], "action": "klaar"})
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_klaar_mixed_fulfilment_types(self) -> None:
        pickup = self._create_order(fulfilment_type="pickup")
        delivery = self._create_order(fulfilment_type="delivery")
        resp = self._post({"order_ids": [pickup.pk, delivery.pk], "action": "klaar"})
        data = resp.json()
        self.assertEqual(data["updated"], 2)
        pickup.refresh_from_db()
        delivery.refresh_from_db()
        self.assertEqual(pickup.status, "ready_pickup")
        self.assertEqual(delivery.status, "ready_shipping")

    def test_klaar_cancelled_order_refused_vangnet(self) -> None:
        """T8-vangnet: 'klaar' op een geannuleerde order mis-transitioneert niet.

        De buitendeur (frontend selectedHasTerminal) schakelt de knop uit; mocht
        een caller die overslaan, dan weigert de transition-guard netjes
        (updated=0, error per order, status blijft cancelled).
        """
        order = self._create_order(status="cancelled")
        resp = self._post({"order_ids": [order.pk], "action": "klaar"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["updated"], 0)
        self.assertEqual(len(data["errors"]), 1)
        self.assertEqual(data["errors"][0]["order_id"], order.pk)
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")

    def test_klaar_mixed_active_and_cancelled(self) -> None:
        """Normale selectie blijft ongewijzigd: actieve order gaat door, terminale niet."""
        active = self._create_order(status="processing", fulfilment_type="pickup")
        cancelled = self._create_order(status="cancelled")
        resp = self._post({"order_ids": [active.pk, cancelled.pk], "action": "klaar"})
        data = resp.json()
        self.assertEqual(data["updated"], 1)
        self.assertEqual(len(data["errors"]), 1)
        active.refresh_from_db()
        cancelled.refresh_from_db()
        self.assertEqual(active.status, "ready_pickup")
        self.assertEqual(cancelled.status, "cancelled")

    # --- Actie "verzenden" ---

    def test_verzenden_ready_shipping_becomes_completed(self) -> None:
        order = self._create_order(status="ready_shipping", fulfilment_type="delivery")
        resp = self._post({"order_ids": [order.pk], "action": "verzenden"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["updated"], 1)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    def test_verzenden_processing_order_returns_error(self) -> None:
        order = self._create_order(status="processing")
        resp = self._post({"order_ids": [order.pk], "action": "verzenden"})
        data = resp.json()
        self.assertEqual(data["updated"], 0)
        self.assertEqual(len(data["errors"]), 1)
        self.assertEqual(data["errors"][0]["order_id"], order.pk)

    # --- Tenant isolatie ---

    def test_other_tenant_orders_ignored(self) -> None:
        other_tenant = Tenant.objects.create(name="Andere Bakkerij", slug="andere", domain="")
        other_location = PickupLocation.objects.create(name="Andere", tenant=other_tenant)
        other_order = Order.objects.create(
            tenant=other_tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=other_location,
            total=Decimal("25.00"),
            is_seen=True,
        )
        resp = self._post({"order_ids": [other_order.pk], "action": "klaar"})
        data = resp.json()
        self.assertEqual(data["updated"], 0)
        other_order.refresh_from_db()
        self.assertEqual(other_order.status, "processing")

    # --- Auth ---

    def test_unauthenticated_redirects(self) -> None:
        self.client.logout()
        resp = self._post({"order_ids": [1], "action": "klaar"})
        self.assertEqual(resp.status_code, 302)

    # --- Audit trail ---

    def test_status_log_created_per_order(self) -> None:
        o1 = self._create_order()
        o2 = self._create_order()
        self._post({"order_ids": [o1.pk, o2.pk], "action": "klaar"})
        self.assertEqual(OrderStatusLog.objects.filter(order=o1).count(), 1)
        self.assertEqual(OrderStatusLog.objects.filter(order=o2).count(), 1)

    # --- Email triggering ---

    @patch("orders.services.order_status.OrderStatusService._send_ready_for_pickup_email")
    def test_emails_triggered_on_klaar(self, mock_email: Any) -> None:
        order = self._create_order(fulfilment_type="pickup")
        self._post({"order_ids": [order.pk], "action": "klaar"})
        mock_email.assert_called_once()

    def test_verzenden_emails_sent_is_zero(self) -> None:
        """ready_shipping -> completed has no email side-effect in OrderStatusService."""
        order = self._create_order(status="ready_shipping", fulfilment_type="delivery")
        resp = self._post({"order_ids": [order.pk], "action": "verzenden"})
        data = resp.json()
        self.assertEqual(data["updated"], 1)
        self.assertEqual(data["emails_sent"], 0)

    # --- Validation ---

    def test_empty_order_ids_returns_error(self) -> None:
        resp = self._post({"order_ids": [], "action": "klaar"})
        self.assertEqual(resp.status_code, 400)

    def test_invalid_action_returns_error(self) -> None:
        resp = self._post({"order_ids": [1], "action": "onzin"})
        self.assertEqual(resp.status_code, 400)

    def test_invalid_json_returns_error(self) -> None:
        resp = self.client.post(
            self.url,
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    # --- Actie "voltooien" ---

    def test_voltooien_processing_becomes_completed(self) -> None:
        order = self._create_order(status="processing")
        resp = self._post({"order_ids": [order.pk], "action": "voltooien"})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["updated"], 1)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    def test_voltooien_ready_pickup_becomes_completed(self) -> None:
        order = self._create_order(status="ready_pickup")
        resp = self._post({"order_ids": [order.pk], "action": "voltooien"})
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    def test_voltooien_ready_shipping_becomes_completed(self) -> None:
        order = self._create_order(status="ready_shipping", fulfilment_type="delivery")
        resp = self._post({"order_ids": [order.pk], "action": "voltooien"})
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    def test_voltooien_pending_returns_error(self) -> None:
        order = self._create_order(status="pending")
        resp = self._post({"order_ids": [order.pk], "action": "voltooien"})
        data = resp.json()
        self.assertEqual(data["updated"], 0)
        self.assertEqual(len(data["errors"]), 1)

    def test_voltooien_completed_returns_error(self) -> None:
        order = self._create_order(status="completed")
        resp = self._post({"order_ids": [order.pk], "action": "voltooien"})
        data = resp.json()
        self.assertEqual(data["updated"], 0)
        self.assertEqual(len(data["errors"]), 1)

    def test_voltooien_mixed_statuses(self) -> None:
        processing = self._create_order(status="processing")
        ready = self._create_order(status="ready_pickup")
        pending = self._create_order(status="pending")
        resp = self._post(
            {
                "order_ids": [processing.pk, ready.pk, pending.pk],
                "action": "voltooien",
            }
        )
        data = resp.json()
        self.assertEqual(data["updated"], 2)
        self.assertEqual(len(data["errors"]), 1)
        processing.refresh_from_db()
        ready.refresh_from_db()
        pending.refresh_from_db()
        self.assertEqual(processing.status, "completed")
        self.assertEqual(ready.status, "completed")
        self.assertEqual(pending.status, "pending")

    def test_voltooien_emails_sent_is_zero(self) -> None:
        order = self._create_order(status="ready_pickup")
        resp = self._post({"order_ids": [order.pk], "action": "voltooien"})
        data = resp.json()
        self.assertEqual(data["emails_sent"], 0)

    def test_voltooien_creates_status_log(self) -> None:
        order = self._create_order(status="processing")
        self._post({"order_ids": [order.pk], "action": "voltooien"})
        log = OrderStatusLog.objects.filter(order=order).first()
        self.assertIsNotNone(log)
        assert log is not None
        self.assertEqual(log.old_status, "processing")
        self.assertEqual(log.new_status, "completed")
