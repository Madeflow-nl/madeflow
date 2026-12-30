"""Betalen na de afhaal- of bezorgdag kan niet meer (docs/features/checkout-post.md, punt 5)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order


class RetryDatumVoorbijTests(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 14, 12, 0, 0)  # woensdag

    def _order(self, dag: date, created_via: str = "webshop") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("15.00"),
            status="failed",
            payment_method="mollie",
            created_via=created_via,
            delivery_date=dag,
            fulfilment_type="delivery",
            tracking_token=uuid.uuid4(),
        )

    @patch("shop.views.status.PaymentService")
    def test_retry_geweigerd_na_de_dag(self, mock_service: MagicMock) -> None:
        order = self._order(date(2026, 10, 13))
        resp = self.client.post(
            f"/betaling/opnieuw/{order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertRedirects(
            resp, f"/betaling/mislukt/{order.tracking_token}/", fetch_redirect_response=False
        )
        mock_service.return_value.create_payment.assert_not_called()

    @patch("shop.views.status.PaymentService")
    def test_retry_voor_de_dag_gaat_door(self, mock_service: MagicMock) -> None:
        mock_service.return_value.create_payment.return_value = (None, "https://mollie.test/x")
        order = self._order(date(2026, 10, 15))
        resp = self.client.post(
            f"/betaling/opnieuw/{order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertEqual(resp.status_code, 200)
        mock_service.return_value.create_payment.assert_called_once()

    @patch("shop.views.status.PaymentService")
    def test_backoffice_order_mag_achteraf_betalen(self, mock_service: MagicMock) -> None:
        mock_service.return_value.create_payment.return_value = (None, "https://mollie.test/x")
        order = self._order(date(2026, 10, 1), created_via="backoffice")
        resp = self.client.post(
            f"/betaling/opnieuw/{order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertEqual(resp.status_code, 200)

    def test_mislukt_pagina_zonder_betaalknop(self) -> None:
        order = self._order(date(2026, 10, 13))
        resp = self.client.get(
            f"/betaling/mislukt/{order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertContains(resp, "Voor deze dag kun je niet meer bestellen")
        self.assertNotContains(resp, "Je bestelling staat nog open")
        self.assertNotContains(resp, f"/betaling/opnieuw/{order.tracking_token}/")

    def test_mislukt_pagina_voor_de_dag_met_betaalknop(self) -> None:
        order = self._order(date(2026, 10, 15))
        resp = self.client.get(
            f"/betaling/mislukt/{order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertNotContains(resp, "Voor deze dag kun je niet meer bestellen")
        self.assertContains(resp, f"/betaling/opnieuw/{order.tracking_token}/")

    @patch("shop.views.status.PaymentService")
    def test_oude_webshoporder_zonder_herkomst_ook_geweigerd(self, mock_service: MagicMock) -> None:
        order = self._order(date(2026, 4, 20), created_via="")
        resp = self.client.post(
            f"/betaling/opnieuw/{order.tracking_token}/", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertEqual(resp.status_code, 302)
        mock_service.return_value.create_payment.assert_not_called()
