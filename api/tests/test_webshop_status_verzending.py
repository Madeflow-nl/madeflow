"""Status-API levert de volgstappen bij post, PII-minimaal (COMMIT_21a)."""

from __future__ import annotations

from decimal import Decimal

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from orders.models import Order


@override_settings(RATELIMIT_ENABLE=False)
class StatusVerzendingTests(MadeFlowTestCase):
    def _order(self, **velden: object) -> tuple[Order, str]:
        data: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10"),
            "shipping_address_1": "Geheimstraat 9",
            "shipping_city": "Ergens",
        }
        data.update(velden)
        order = Order.objects.create(**data)
        return order, order.set_tracking_token()

    def _get(self, token: str) -> tuple[dict[str, object], int]:
        with CaptureQueriesContext(connection) as ctx:
            response = APIClient().get(f"/api/orders/{token}/status/")
        self.assertEqual(response.status_code, 200)
        return response.json(), len(ctx.captured_queries)

    def test_post_order_krijgt_verzending_zonder_pii(self) -> None:
        order, token = self._order()
        order.save()
        body, _n = self._get(token)
        verzending = body["verzending"]
        assert isinstance(verzending, dict)
        self.assertEqual(verzending["soort"], "pakket")
        self.assertEqual(len(verzending["stappen"]), 4)
        tekst = str(body)
        self.assertNotIn("Geheimstraat", tekst)
        self.assertNotIn(self.customer.email, tekst)

    def test_andere_orders_null_en_twee_queries_meer(self) -> None:
        gewoon, token_gewoon = self._order(shipping_method="")
        gewoon.save()
        post, token_post = self._order()
        post.save()
        self._get(token_gewoon)
        body, n_gewoon = self._get(token_gewoon)
        self.assertIsNone(body["verzending"])
        _b, n_post = self._get(token_post)
        # Post vóór verzending: zending (volgstappen) + lopende retouren (retourformulier).
        self.assertEqual(n_post - n_gewoon, 2)
