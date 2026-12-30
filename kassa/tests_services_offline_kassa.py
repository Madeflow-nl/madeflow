"""Tests voor kassa offline afrekenen: tijdstip, gate, notitie en idempotente herhaling."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.services.checkout import checkout_counter_sale
from kassa.services.offline_kassa import (
    OfflineVerkoopGeweigerd,
    controleer_offline_tijdstip,
    offline_notitie,
    zet_offline_tijdstip,
)
from orders.models import Order
from payments.models import Payment
from products.models import Product, ProductPrice

_RECEIPT_PATH = "kassa.services.checkout.enqueue_receipt"


class OfflineTijdstipServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.nu = timezone.now()

    def _gate(self, aan: bool) -> None:
        self.tenant.offline_kassa_enabled = aan
        self.tenant.save(update_fields=["offline_kassa_enabled"])

    def test_gate_uit_weigert(self) -> None:
        with self.assertRaises(OfflineVerkoopGeweigerd):
            controleer_offline_tijdstip(self.tenant, self.nu, nu=self.nu)

    def test_binnen_venster_mag(self) -> None:
        self._gate(True)
        moment = self.nu - timedelta(hours=3)
        self.assertEqual(controleer_offline_tijdstip(self.tenant, moment, nu=self.nu), moment)

    def test_ouder_dan_zeven_dagen_weigert(self) -> None:
        self._gate(True)
        with self.assertRaises(OfflineVerkoopGeweigerd):
            controleer_offline_tijdstip(self.tenant, self.nu - timedelta(days=8), nu=self.nu)

    def test_ver_in_de_toekomst_weigert(self) -> None:
        self._gate(True)
        with self.assertRaises(OfflineVerkoopGeweigerd):
            controleer_offline_tijdstip(self.tenant, self.nu + timedelta(hours=1), nu=self.nu)

    def test_notitie_noemt_tijd_en_pin_op_los_apparaat(self) -> None:
        notitie = offline_notitie(self.nu, "pin", nu=self.nu)
        self.assertIn("Offline afgerekend op", notitie)
        self.assertIn("pin op los pinapparaat", notitie)


class OfflineCheckoutServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.offline_kassa_enabled = True
        self.tenant.save(update_fields=["offline_kassa_enabled"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _lines(self) -> list[dict[str, object]]:
        return [{"product_id": self.product.pk, "quantity": 2, "selected_option_ids": []}]

    @patch(_RECEIPT_PATH, return_value=True)
    def test_offline_pin_wordt_geboekt_met_notitie(self, _mock: MagicMock) -> None:
        moment = timezone.now() - timedelta(hours=2)
        result = checkout_counter_sale(
            tenant=self.tenant,
            lines=self._lines(),
            method="pin",
            idempotency_key=uuid4(),
            offline_afgerekend_op=moment,
        )
        self.assertEqual(result.order.status, "completed")
        self.assertEqual(result.payment.method, "pin")
        self.assertIn("pin op los pinapparaat", result.order.notes)

    @patch(_RECEIPT_PATH, return_value=True)
    def test_zet_offline_tijdstip_zet_alle_drie_de_momenten(self, _mock: MagicMock) -> None:
        result = checkout_counter_sale(
            tenant=self.tenant, lines=self._lines(), method="contant", idempotency_key=uuid4()
        )
        moment = timezone.now() - timedelta(days=3)
        zet_offline_tijdstip(result.order, result.payment, moment)
        result.order.refresh_from_db()
        result.payment.refresh_from_db()
        self.assertEqual(result.order.completed_at, moment)
        self.assertEqual(result.order.order_date, moment)
        self.assertEqual(result.payment.paid_at, moment)

    @patch(_RECEIPT_PATH, return_value=True)
    def test_herhaling_met_zelfde_sleutel_boekt_niet_dubbel(self, _mock: MagicMock) -> None:
        key = uuid4()
        moment = timezone.now() - timedelta(minutes=30)
        for _ in range(3):
            checkout_counter_sale(
                tenant=self.tenant,
                lines=self._lines(),
                method="contant",
                idempotency_key=key,
                offline_afgerekend_op=moment,
            )
        orders = Order.objects.for_tenant(self.tenant).filter(idempotency_key=str(key))
        self.assertEqual(orders.count(), 1)
        self.assertEqual(Payment.objects.filter(order=orders.get()).count(), 1)

    @patch(_RECEIPT_PATH, return_value=True)
    def test_vangnet_gate_uit_boekt_niets(self, _mock: MagicMock) -> None:
        self.tenant.offline_kassa_enabled = False
        self.tenant.save(update_fields=["offline_kassa_enabled"])
        with self.assertRaises(OfflineVerkoopGeweigerd):
            checkout_counter_sale(
                tenant=self.tenant,
                lines=self._lines(),
                method="contant",
                idempotency_key=uuid4(),
                offline_afgerekend_op=timezone.now(),
            )
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())


# De test stuurt een eigen kassa-host mee; zonder dit weigert Django hem buiten DEBUG
# (zoals in de Docker-testrun) met een kale 400 nog voor de view draait.
@override_settings(ALLOWED_HOSTS=["*"])
class OfflineCheckoutViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.offline_kassa_enabled = True
        self.tenant.save(update_fields=["domain", "offline_kassa_enabled"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.cashier_client = Client()
        self.cashier_client.login(username="kassa1", password="pw")  # noqa: S106

    def _post(self, **extra: object) -> object:
        payload = {
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "method": "pin",
            "idempotency_key": str(uuid4()),
            **extra,
        }
        return self.cashier_client.post(
            "/api/checkout/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    @patch(_RECEIPT_PATH, return_value=True)
    def test_offline_verkoop_komt_binnen(self, _mock: MagicMock) -> None:
        moment = (timezone.now() - timedelta(hours=1)).isoformat()
        resp = self._post(offline_afgerekend_op=moment)
        self.assertEqual(resp.status_code, 200)  # type: ignore[attr-defined]
        order = Order.objects.get(pk=resp.json()["order_id"])  # type: ignore[attr-defined]
        self.assertIn("Offline afgerekend op", order.notes)

    @patch(_RECEIPT_PATH, return_value=True)
    def test_te_oude_offline_verkoop_geeft_400(self, _mock: MagicMock) -> None:
        moment = (timezone.now() - timedelta(days=9)).isoformat()
        resp = self._post(offline_afgerekend_op=moment)
        self.assertEqual(resp.status_code, 400)  # type: ignore[attr-defined]
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())

    @patch(_RECEIPT_PATH, return_value=True)
    def test_gewone_verkoop_zonder_tijdstip_ongewijzigd(self, _mock: MagicMock) -> None:
        resp = self._post()
        self.assertEqual(resp.status_code, 200)  # type: ignore[attr-defined]
        order = Order.objects.get(pk=resp.json()["order_id"])  # type: ignore[attr-defined]
        self.assertNotIn("Offline", order.notes)
