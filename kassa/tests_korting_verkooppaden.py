"""Korting en actiecode op alle Verkoop-betaalpaden: contant/pin, QR, pinterminal en bitcoin."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa import tests_bitcoin, tests_qr, tests_services_pin_sale
from kassa.models import KassaTrustedDevice
from kassa.services.checkout import start_qr_sale
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from kassa.services.kassa_korting import KORTING_PIN_NUL, KassaKorting
from orders.models import ManualDiscount, Order
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice
from promotions.models import PromoCode, PromoRedemption

_CREATE, _LINK, _LINK_CALL = tests_bitcoin._CREATE, tests_bitcoin._LINK, tests_bitcoin._LINK_CALL
_CLIENT = tests_services_pin_sale._CLIENT

_RECEIPT_PATH = "kassa.services.checkout.enqueue_receipt"
_RATE = "promotions.services.redemption_discount.eur_rate"


def _kassier(test: Any, username: str) -> Client:
    """Tenant op een kassa-host, een product van 5,00 incl. en een ingelogde kassier."""
    test.tenant.domain = "testbakkerij.nl"
    test.tenant.save(update_fields=["domain"])
    test.kassa_host = "kassa.testbakkerij.nl"
    TenantRoutingMiddleware.invalidate_cache()
    test.product = Product.objects.create(
        tenant=test.tenant, name="Brood", is_active=True, vat_category=test.vat_laag
    )
    ProductPrice.objects.create(
        product=test.product,
        category=test.price_category,
        price=incl_to_excl(Decimal("5.00"), test.vat_laag.rate),
    )
    test.cashier = User.objects.create_user(username=username, password="pw")  # noqa: S106
    TenantStaff.objects.create(user=test.cashier, tenant=test.tenant, role=TenantStaff.ROLE_CASHIER)
    client = Client()
    client.login(username=username, password="pw")  # noqa: S106
    return client


def _prijs(test: Any, incl: str) -> None:
    """Zet het testproduct op een ronde prijs incl. btw."""
    ProductPrice.objects.filter(product=test.product).update(
        price=incl_to_excl(Decimal(incl), test.vat_laag.rate)
    )


def _code(test: Any, code: str, kind: str, **fields: Any) -> PromoCode:
    test.tenant.promo_codes_enabled = True
    test.tenant.save(update_fields=["promo_codes_enabled"])
    values: dict[str, Any] = {
        "min_amount_incl": Decimal("0"),
        "starts_at": timezone.now() - timedelta(days=1),
        "ends_at": timezone.now() + timedelta(days=30),
        "is_active": True,
        **fields,
    }
    return PromoCode.objects.create(tenant=test.tenant, code=code, kind=kind, **values)


@override_settings(ALLOWED_HOSTS=["*"])
class ContantKortingViewTests(MadeFlowTestCase):
    """Via /api/checkout/ (contant en pin-zonder-terminal, ook de offline-wachtrij)."""

    kassa_host: str
    product: Product
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        self.cashier_client = _kassier(self, "kassakorting")  # 2 stuks = 10,00
        patcher = patch(_RECEIPT_PATH, return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _payload(self) -> dict[str, Any]:
        return {
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "method": "contant",
            "idempotency_key": str(uuid4()),
        }

    def _afreken(self, korting: dict[str, Any] | None, **extra: Any) -> Any:
        payload = {**self._payload(), **extra}
        if korting is not None:
            payload["korting"] = korting
        return self.cashier_client.post(
            "/api/checkout/",
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_handmatige_euro_en_procent(self) -> None:
        resp = self._afreken({"soort": "eur", "waarde": "2.50"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["total"], "7.50")
        order = Order.objects.get(pk=resp.json()["order_id"])
        self.assertEqual(order.payments.get().amount, Decimal("7.50"))
        self.assertEqual(ManualDiscount.objects.get(order=order).given_by, self.cashier)
        resp = self._afreken({"soort": "pct", "waarde": "10"})
        self.assertEqual(resp.json()["total"], "9.00")

    def test_actiecode_zonder_email(self) -> None:
        _code(self, "TESTBON1", PromoCode.KIND_EUR, discount_amount=Decimal("12.50"), max_uses=1)
        resp = self._afreken({"soort": "code", "code": "testbon1"})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp.json()["total"], "0.00")
        tweede = self._afreken({"soort": "code", "code": "TESTBON1"})
        self.assertEqual(tweede.status_code, 400)
        self.assertEqual(Order.objects.count(), 1)

    def test_meegestuurd_bedrag_wordt_genegeerd(self) -> None:
        resp = self._afreken({"soort": "pct", "waarde": "10", "bedrag": "9.99"})
        self.assertEqual(resp.json()["total"], "9.00")

    def test_ongeldige_korting_400_zonder_order(self) -> None:
        for korting in (
            {"soort": "pct", "waarde": "150"},
            {"soort": "eur", "waarde": "0"},
            {"soort": "eur"},
            {"soort": "code", "code": " "},
            {"soort": "gratis", "waarde": "1"},
        ):
            with self.subTest(korting=korting):
                self.assertEqual(self._afreken(korting).status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_onbekende_code_400(self) -> None:
        resp = self._afreken({"soort": "code", "code": "BESTAATNIET"})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_dubbel_afrekenen_een_order_een_verzilvering(self) -> None:
        _code(self, "KASSATEST", PromoCode.KIND_EUR, discount_amount=Decimal("1.00"))
        payload = {**self._payload(), "korting": {"soort": "code", "code": "KASSATEST"}}
        for _ in range(2):
            resp = self.cashier_client.post(
                "/api/checkout/",
                data=json.dumps(payload),
                content_type="application/json",
                HTTP_HOST=self.kassa_host,
            )
            self.assertEqual(resp.status_code, 200)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(PromoRedemption.objects.count(), 1)

    def test_offline_handmatig_wel_code_niet(self) -> None:
        self.tenant.offline_kassa_enabled = True
        self.tenant.save(update_fields=["offline_kassa_enabled"])
        _code(self, "KASSATEST", PromoCode.KIND_EUR, discount_amount=Decimal("1.00"))
        offline = {"offline_afgerekend_op": timezone.now().isoformat()}
        code = self._afreken({"soort": "code", "code": "KASSATEST"}, **offline)
        self.assertEqual(code.status_code, 400)
        handmatig = self._afreken({"soort": "eur", "waarde": "1.00"}, **offline)
        self.assertEqual(handmatig.status_code, 200, handmatig.content)
        self.assertEqual(handmatig.json()["total"], "9.00")


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class QrKortingTests(MadeFlowTestCase):
    kassa_host: str
    product: Product
    cashier: User

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        _kassier(self, "kassaqr")

    def _qr(self, mock_cls: MagicMock, korting: KassaKorting) -> Order:
        client = MagicMock()
        client.payments.create.return_value = tests_qr._mollie_create_mock()
        mock_cls.return_value = client
        result = start_qr_sale(
            tenant=self.tenant,
            lines=[{"product_id": self.product.pk, "quantity": 2}],
            idempotency_key=uuid4(),
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
            korting=korting,
        )
        return result.order

    @patch("payments.services.MollieClient")
    def test_qr_rekent_het_gekorte_bedrag_af(self, mock_cls: MagicMock) -> None:
        order = self._qr(mock_cls, KassaKorting("pct", Decimal("20")))
        self.assertEqual(order.total, Decimal("8.00"))
        amount = mock_cls.return_value.payments.create.call_args.args[0]["amount"]["value"]
        self.assertEqual(amount, "8.00")

    @patch("payments.services.MollieClient")
    def test_qr_honderd_procent_rondt_af_zonder_mollie(self, mock_cls: MagicMock) -> None:
        order = self._qr(mock_cls, KassaKorting("pct", Decimal("100")))
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual(order.status, "completed")
        mock_cls.return_value.payments.create.assert_not_called()


class BitcoinKortingTests(tests_bitcoin._BitcoinViewTestBase):
    @patch(_RATE, return_value=Decimal("89123.45"))
    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_sats_code_geldt_bij_bitcoin(
        self, mock_create: MagicMock, _link: MagicMock, _rate: MagicMock
    ) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")
        _prijs(self, "5.00")
        _code(self, "SATS", PromoCode.KIND_SATS, discount_sats=2100)
        resp = self._post({**self._payload(), "korting": {"soort": "code", "code": "SATS"}})
        self.assertEqual(resp.status_code, 200, resp.content)
        order = Order.objects.get(pk=resp.json()["order_id"])
        self.assertEqual(order.total, Decimal("3.13"))
        self.assertEqual(PromoRedemption.objects.get(order=order).discount_sats, 2100)

    @patch(_LINK_CALL, return_value=(_LINK, Decimal("55514.1")))
    @patch(_CREATE)
    def test_handmatige_korting_bij_bitcoin(self, mock_create: MagicMock, _link: MagicMock) -> None:
        mock_create.side_effect = lambda order, **_kw: (self._payment_for(order), "url")
        _prijs(self, "5.00")
        resp = self._post({**self._payload(), "korting": {"soort": "eur", "waarde": "1.00"}})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Order.objects.get(pk=resp.json()["order_id"]).total, Decimal("4.00"))


@override_settings(ALLOWED_HOSTS=["*"])
class PinKortingTests(tests_services_pin_sale._PinFixtureMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        cashier = User.objects.create_user(username="kassapin", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=cashier,
            device_token_hash=hash_device_token("device-token-korting"),
            selected_terminal=self.terminal,
            label="Balie",
        )
        self.client = Client()
        self.client.login(username="kassapin", password="pw")  # noqa: S106
        self.client.cookies[DEVICE_TOKEN_COOKIE] = "device-token-korting"

    def _payload(self) -> dict[str, Any]:
        return {
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "idempotency_key": str(uuid4()),
        }

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        return self.client.post(
            path, data=json.dumps(body), content_type="application/json", HTTP_HOST=self.kassa_host
        )

    @patch(_CLIENT)
    def test_pin_met_procent_korting(self, mock_cls: MagicMock) -> None:
        tests_services_pin_sale._client_with_create(mock_cls)
        _prijs(self, "5.00")
        body = {**self._payload(), "korting": {"soort": "pct", "waarde": "10"}}
        resp = self._post("/api/pin/start/", body)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(Order.objects.get(pk=resp.json()["order_id"]).total, Decimal("4.50"))

    @patch(_CLIENT)
    def test_pin_op_nul_wordt_geweigerd_zonder_order(self, mock_cls: MagicMock) -> None:
        client = tests_services_pin_sale._client_with_create(mock_cls)
        body = {**self._payload(), "korting": {"soort": "pct", "waarde": "100"}}
        resp = self._post("/api/pin/start/", body)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.json()["detail"], KORTING_PIN_NUL)
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())
        client.payments.create.assert_not_called()
