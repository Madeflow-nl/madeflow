"""GET /api/open-order/<token>/ en POST .../aanpassen/ (docs/features/checkout-post.md, punt 5)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from payments.models import Payment

_CLIENT = "payments.services.MollieClient"


def _mollie(status: str = "open", *, is_cancelable: bool = True) -> MagicMock:
    betaling = MagicMock()
    betaling.status = status
    betaling.is_cancelable = is_cancelable
    betaling.checkout_url = "https://mollie.test/checkout/tr_1"
    return betaling


class _Opzet(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 14, 12, 0, 0)  # woensdag, vóór de bezorgdag 15 okt

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.api = APIClient()
        self.tenant.mollie_api_key = "test_dummy"
        self.tenant.save(update_fields=["mollie_api_key"])

    def _order(self, status: str = "pending", tenant: Tenant | None = None) -> Order:
        tenant = tenant or self.tenant
        klant = (
            self.customer
            if tenant == self.tenant
            else Customer.objects.create(tenant=tenant, name="B", email="b@example.com")
        )
        order = Order.objects.create(
            tenant=tenant,
            customer=klant,
            status=status,
            payment_method="mollie",
            created_via="webshop",
            order_date=timezone.now(),
            total=Decimal("12.95"),
            delivery_date=date(2026, 10, 15),
            fulfilment_type="delivery",
        )
        Payment.objects.create(
            order=order, amount=Decimal("12.95"), status="pending", mollie_payment_id="tr_1"
        )
        return order

    def _get(self, token: str, host: str = TwoTenantTestCase.TENANT_DOMAIN) -> Any:
        return self.api.get(f"/api/open-order/{token}/", HTTP_HOST=host)

    def _aanpassen(self, token: str, host: str = TwoTenantTestCase.TENANT_DOMAIN) -> Any:
        return self.api.post(f"/api/open-order/{token}/aanpassen/", HTTP_HOST=host)


@override_settings(RATELIMIT_ENABLE=False)
@patch(_CLIENT)
class OpenOrderApiTests(_Opzet):
    def test_open_order_kaartgegevens(self, client_cls: MagicMock) -> None:
        client_cls.return_value.payments.get.return_value = _mollie()
        order = self._order()
        response = self._get(str(order.tracking_token))
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["toestand"], "open")
        self.assertEqual(body["bestelnummer"], order.order_number)
        self.assertEqual(body["totaal"], "12.95")
        self.assertEqual(body["checkout_url"], "https://mollie.test/checkout/tr_1")
        self.assertEqual(body["opnieuw_url"], f"/betaling/opnieuw/{order.tracking_token}/")
        self.assertEqual(body["bevestiging_url"], f"/bevestiging/{order.tracking_token}/")
        self.assertNotIn("email", str(body))

    def test_andere_tenant_en_onzin_404(self, client_cls: MagicMock) -> None:
        andere = self._order(tenant=self.other_tenant)
        self.assertEqual(self._get(str(andere.tracking_token)).status_code, 404)
        self.assertEqual(self._get("onzin").status_code, 404)
        self.assertEqual(self._aanpassen(str(andere.tracking_token)).status_code, 404)
        andere.refresh_from_db()
        self.assertEqual(andere.status, "pending")

    def test_aanpassen_laat_vervallen(self, client_cls: MagicMock) -> None:
        client_cls.return_value.payments.get.return_value = _mollie(is_cancelable=True)
        order = self._order()
        response = self._aanpassen(str(order.tracking_token))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["toestand"], "vervallen")
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")

    def test_aanpassen_betaald_naar_bevestiging(self, client_cls: MagicMock) -> None:
        client_cls.return_value.payments.get.return_value = _mollie("paid", is_cancelable=False)
        order = self._order()
        body = self._aanpassen(str(order.tracking_token)).json()
        self.assertEqual(body["toestand"], "betaald")
        self.assertEqual(body["bevestiging_url"], f"/bevestiging/{order.tracking_token}/")
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_mollie_fout_503_niets_gewijzigd(self, client_cls: MagicMock) -> None:
        from mollie.api.error import Error as MollieError

        client_cls.return_value.payments.get.side_effect = MollieError("timeout")
        order = self._order()
        response = self._aanpassen(str(order.tracking_token))
        self.assertEqual(response.status_code, 503)
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_get_mag_niet_aanpassen(self, client_cls: MagicMock) -> None:
        order = self._order()
        response = self.api.get(
            f"/api/open-order/{order.tracking_token}/aanpassen/", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertEqual(response.status_code, 405)


@override_settings(RATELIMIT_ENABLE=True)
class OpenOrderRemTests(_Opzet):
    def test_aanpassen_rem_per_ip(self) -> None:
        codes = [
            self._aanpassen("00000000-0000-4000-8000-000000000000").status_code for _ in range(11)
        ]
        self.assertEqual(codes[:10], [404] * 10)
        self.assertEqual(codes[10], 403)
