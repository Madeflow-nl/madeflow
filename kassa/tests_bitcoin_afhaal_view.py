"""Tests voor de HTTP-laag van bitcoin tegen een afhaal-order.

De business-kern (restbedrag, marker, grendels) staat in
``kassa/tests_bitcoin_afhaal.py``; hier gaat het om wat er over HTTP
binnenkomt en teruggaat.
"""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import Client

from core.models import TenantStaff
from kassa.tests_services_bitcoin_afhaal import _PickupBitcoinTestBase

_LINK = "lightning:lnbc18020n1p4g2mlu"
_CREATE = "payments.services_btcpay.BtcpayService.create_invoice"
_LINK_CALL = "payments.services_btcpay.BtcpayService.lightning_payment_details"


class PickupBitcoinViewTests(_PickupBitcoinTestBase):
    """De HTTP-laag eromheen."""

    def setUp(self) -> None:
        super().setUp()
        self.cashier = User.objects.create_user(username="kassapu", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client_ = Client()
        self.client_.login(username="kassapu", password="pw")

    def _post(self, payload: dict[str, object], client: Client | None = None):  # type: ignore[no-untyped-def]
        return (client or self.client_).post(
            "/api/pickup/bitcoin/start/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_happy_path_geeft_qr_en_openstaand_bedrag(
        self, mock_create: MagicMock, mock_link: MagicMock
    ) -> None:
        mock_create.side_effect = self._fake_invoice
        order = self._pickup_order(total="50.00")
        self._paid_part(order, "37.50")

        resp = self._post({"order_id": order.pk})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["payment_link"], _LINK)
        self.assertEqual(body["outstanding"], "12.50")

    def test_al_betaalde_order_geeft_409(self) -> None:
        order = self._pickup_order(total="50.00")
        self._paid_part(order, "50.00")

        resp = self._post({"order_id": order.pk})

        self.assertEqual(resp.status_code, 409)

    def test_zonder_kassiersrol_geweigerd(self) -> None:
        User.objects.create_user(username="norole_pu", password="pw")  # noqa: S106
        client = Client()
        client.login(username="norole_pu", password="pw")
        order = self._pickup_order()

        resp = self._post({"order_id": order.pk}, client=client)

        self.assertIn(resp.status_code, (302, 403))

    def test_bitcoin_uit_geeft_400(self) -> None:
        self.tenant.bitcoin_enabled = False
        self.tenant.save(update_fields=["bitcoin_enabled"])
        order = self._pickup_order()

        resp = self._post({"order_id": order.pk})

        self.assertEqual(resp.status_code, 400)
