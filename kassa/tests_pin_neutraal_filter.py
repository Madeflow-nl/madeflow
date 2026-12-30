"""De kassa vindt een lopende pin van elke aanbieder (ADR-0020, CCV_4b).

Statuscheck, annuleren, opzij zetten en tafel afbreken zoeken op "heeft een
aanbiederkenmerk", niet op het Mollie-kenmerk. De neppe aanbieder hier gebruikt het
neutrale paar ``pos_provider`` + ``pos_reference``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from kassa.services.pin_sale import set_aside_pin_payment
from kassa.services.tafel_betalen import cancel_pin_for_table
from kassa.tests_pin_betaalwijze import _NepCcv
from kassa.tests_services_pin_sale import _CLIENT, _PinFixtureMixin
from kassa.tests_services_tafel_betalen import _TafelBetalenBase
from orders.models import Order
from payments.models import HAS_PROVIDER_REFERENCE_Q, Payment
from payments.terminal_providers import PROVIDERS


def _hang_nep_in(test: Any) -> _NepCcv:
    """De neppe neutrale aanbieder onder "ccv"; Mollie mag niet aangeroepen worden."""
    nep = _NepCcv()
    for patcher in (patch.dict(PROVIDERS, {"ccv": nep}), patch(_CLIENT)):
        mock = patcher.start()
        test.addCleanup(patcher.stop)
    test.addCleanup(lambda: mock.assert_not_called())
    return nep


@override_settings(ALLOWED_HOSTS=["*"])
class KassaVindtNeutralePinTests(_PinFixtureMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.terminal.provider = "ccv"
        self.terminal.save(update_fields=["provider"])
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        raw_token = "device-token-neutraal"  # noqa: S105
        KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=cashier,
            device_token_hash=hash_device_token(raw_token),
            selected_terminal=self.terminal,
            label="Balie",
        )
        self.client = Client()
        self.client.login(username="kassa1", password="pw")  # noqa: S106
        self.client.cookies[DEVICE_TOKEN_COOKIE] = raw_token
        self.nep = _hang_nep_in(self)

    def _post(self, path: str, body: dict[str, object]) -> Any:
        return self.client.post(
            path, data=json.dumps(body), content_type="application/json", HTTP_HOST=self.kassa_host
        )

    def _start(self) -> Payment:
        resp = self._post(
            "/api/pin/start/",
            {
                "lines": [{"product_id": self.product.pk, "quantity": 1}],
                "idempotency_key": str(uuid4()),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.order_id = int(resp.json()["order_id"])
        payment = Payment.objects.get(order_id=self.order_id, method="pointofsale")
        self.assertEqual((payment.pos_provider, payment.pos_reference), ("ccv", "nep_1"))
        self.assertIsNone(payment.mollie_payment_id)
        return payment

    def _status(self, order_id: int) -> Any:
        return self.client.get(
            "/api/pin/status/", {"order_id": order_id}, HTTP_HOST=self.kassa_host
        )

    def test_statuscheck_ververst_de_pin_bij_zijn_aanbieder(self) -> None:
        payment = self._start()

        status = self._status(self.order_id)

        self.assertEqual(status.json()["state"], "waiting")
        self.assertEqual(self.nep.gevraagd[-1], "refresh")

    def test_annuleren_leest_en_probeert_in_te_trekken_bij_de_aanbieder(self) -> None:
        payment = self._start()

        resp = self._post("/api/pin/cancel/", {"order_id": self.order_id})

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.nep.gevraagd[-2:], ["read", "cancel"])
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")  # intrekken geweigerd: opzij, niet dood
        self.assertIsNotNone(payment.pos_set_aside_at)
        self.assertEqual(Order.objects.get(pk=self.order_id).status, "cancelled")

    def test_opzij_zetten_vindt_de_pin(self) -> None:
        payment = self._start()

        opzij = set_aside_pin_payment(tenant=self.tenant, order_id=self.order_id)

        self.assertEqual(opzij, payment)
        payment.refresh_from_db()
        self.assertIsNotNone(payment.pos_set_aside_at)

    def test_rij_zonder_kenmerk_wordt_niet_verkozen_boven_de_lopende_pin(self) -> None:
        """Open punt uit ADR-0020: een nieuwere rij zonder kenmerk verdrong de echte pin."""
        payment = self._start()
        Payment.objects.create(
            order_id=self.order_id,
            amount=Decimal("3.00"),
            status="pending",
            method="pointofsale",
        )

        self._status(self.order_id)

        self.assertEqual(self.nep.gevraagd[-1], "refresh")

    def test_qr_betaling_telt_niet_als_lopende_pin(self) -> None:
        payment = self._start()
        Payment.objects.filter(pk=payment.pk).update(method="ideal")
        self.nep.gevraagd.clear()

        self._status(self.order_id)

        self.assertEqual(self.nep.gevraagd, [])

    def test_andere_bakkerij_kan_de_pin_niet_opvragen_of_opzij_zetten(self) -> None:
        payment = self._start()
        self.nep.gevraagd.clear()

        self.assertIsNone(
            Payment.objects.filter(
                HAS_PROVIDER_REFERENCE_Q, order__tenant=self.other_tenant
            ).first()
        )
        with self.assertRaises(Exception):  # noqa: B017 - PinSaleError "Onbekende order"
            set_aside_pin_payment(tenant=self.other_tenant, order_id=self.order_id)
        payment.refresh_from_db()
        self.assertIsNone(payment.pos_set_aside_at)
        self.assertEqual(self.nep.gevraagd, [])


class KenmerkFilterTests(TwoTenantTestCase):
    def test_filter_kent_beide_soorten_kenmerk_en_niets_anders(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date="2026-09-01T10:00:00+00:00",
            total=Decimal("5.00"),
        )

        def maak(**velden: Any) -> Payment:
            return Payment.objects.create(
                order=order, amount=Decimal("5.00"), status="failed", method="pointofsale", **velden
            )

        mollie = maak(mollie_payment_id="tr_filter")
        neutraal = maak(pos_provider="ccv", pos_reference="REF-FILTER")
        maak()
        maak(mollie_payment_id="")
        maak(pos_provider="ccv")

        gevonden = set(Payment.objects.filter(HAS_PROVIDER_REFERENCE_Q, order=order))

        self.assertEqual(gevonden, {mollie, neutraal})


class TafelAfbrekenVindtNeutralePinTests(_TafelBetalenBase):
    def setUp(self) -> None:
        super().setUp()
        self.nep = _hang_nep_in(self)
        self.order = self._open()
        self.betaling = Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            method="pointofsale",
            pos_provider="ccv",
            pos_reference="nep_tafel",
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=str(uuid4()),
        )

    def test_tafel_afbreken_leest_bij_de_aanbieder_en_zet_opzij(self) -> None:
        cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        self.assertEqual(self.nep.gevraagd, ["read", "cancel"])
        self.betaling.refresh_from_db()
        self.assertEqual(self.betaling.status, "pending")
        self.assertIsNotNone(self.betaling.pos_set_aside_at)
