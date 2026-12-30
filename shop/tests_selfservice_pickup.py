"""Tests voor de publieke self-service ophaalpunt-checkout (COMMIT_4).

Kern is de keten-integratietest: POST -> counter-order -> gemockte Mollie-webhook
-> completed -> verschijnt in de dagomzet-aggregatie -> matcht vanzelf in
``payout_sync``. Plus prijs-consistentie (default-categorie, niet hardcoded
retail) en de security/edge-gevallen (opt-in-404, Turnstile, prijs-manipulatie,
tenant-isolatie, idempotentie).

Ratelimit (10/m) is dezelfde decorator als de webshop-order-POST; net als de
webshop-tests draaien deze met de rate-limit uit (conventie - de limit zelf
testen we niet behavioraal, dat is flaky).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.test import override_settings

from core.test_base import TwoTenantTestCase
from orders.models import Order
from orders.services.daily_revenue import generate_daily_revenue
from payments.payout_sync import _match_payments
from payments.services import PaymentService
from products.models import PriceCategory, Product, ProductPrice

_CHECKOUT_URL = "/ophaalpunt/afrekenen/"
_PAGE_URL = "/ophaalpunt/"


def _mollie_create_mock(mollie_id: str) -> MagicMock:
    m = MagicMock()
    m.id = mollie_id
    m.checkout_url = "https://checkout.mollie.test/abc"
    return m


def _mollie_paid_mock(mollie_id: str) -> MagicMock:
    m = MagicMock()
    m.status = "paid"
    m.id = mollie_id
    m.method = "ideal"
    m.paid_at = "2026-03-01T12:00:00+00:00"
    return m


def _settlement(mollie_id: str, sett_value: str) -> MagicMock:
    """Een Mollie-settlement met één betaling (zoals payments/tests_payout_sync.py)."""
    mp = MagicMock()
    mp.id = mollie_id
    mp.settlement_amount = {"value": sett_value, "currency": "EUR"}
    page = MagicMock()
    page.__iter__.side_effect = lambda: iter([mp])
    page.has_next.return_value = False
    s = MagicMock()
    s.payments.list.return_value = page
    return s


@override_settings(ALLOWED_HOSTS=["*"], MOLLIE_API_KEY="test_mock_key", RATELIMIT_ENABLE=False)
class SelfServicePickupChainTests(TwoTenantTestCase):
    """De 'matcht vanzelf'-belofte: POST -> webhook -> dagomzet -> payout."""

    _MOLLIE_ID = "tr_selfservice_chain_1"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.selfservice_pickup_enabled = True
        self.tenant.save(update_fields=["mollie_api_key", "selfservice_pickup_enabled"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _client(self, mock_cls: MagicMock) -> MagicMock:
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock(self._MOLLIE_ID)
        client.payments.get.return_value = _mollie_paid_mock(self._MOLLIE_ID)
        mock_cls.return_value = client
        return client

    def _post(self, payload: dict[str, Any]) -> Any:
        return self.client.post(
            _CHECKOUT_URL,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.TENANT_DOMAIN,
        )

    @patch("payments.services.MollieClient")
    def test_post_webhook_dagomzet_payout_chain(self, mock_cls: MagicMock) -> None:
        self._client(mock_cls)
        resp = self._post(
            {
                "lines": [{"product_id": self.product.pk, "quantity": 2}],
                "idempotency_key": str(uuid4()),
            }
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn("checkout.mollie.test", resp.json()["checkout_url"])

        order = Order.objects.for_tenant(self.tenant).get(pk=resp.json()["order_id"])
        self.assertEqual(order.fulfilment_type, "counter")
        self.assertEqual(order.payment_method, "mollie")
        self.assertNotEqual(order.status, "completed")  # webhook moet nog komen

        # Gemockte Mollie-webhook -> order afgerond.
        PaymentService(tenant=self.tenant).process_webhook(self._MOLLIE_ID)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

        # Dagomzet: verschijnt in de aggregatie op de besteldag (geld-binnen-dag).
        results = generate_daily_revenue(self.tenant, order.order_date.date())
        self.assertTrue(results)
        order.refresh_from_db()
        self.assertIsNotNone(order.daily_revenue_id)

        # Payout: matcht vanzelf op mollie_payment_id (geen nieuwe payout-code nodig).
        match = _match_payments(self.tenant, _settlement(self._MOLLIE_ID, str(order.total)))
        self.assertEqual(match.unmatched_count, 0)
        self.assertEqual(match.matched_settlement, order.total)
        self.assertEqual(len(match.matched_days), 1)

    @patch("payments.services.MollieClient")
    def test_bedankpagina_is_kassa_qr_thanks_niet_webshop_bevestiging(
        self, mock_cls: MagicMock
    ) -> None:
        """De QR-betaling stuurt naar de bestaande kassa-QR-bedankpagina (direct
        betaald, bon), NIET de webshop-bevestiging (bezorging/afhaal/account)."""
        self._client(mock_cls)
        resp = self._post(
            {
                "lines": [{"product_id": self.product.pk, "quantity": 2}],
                "idempotency_key": str(uuid4()),
            }
        )
        order = Order.objects.for_tenant(self.tenant).get(pk=resp.json()["order_id"])
        # Webhook bevestigt de betaling -> order completed (de bedankpagina pollt hierop).
        PaymentService(tenant=self.tenant).process_webhook(self._MOLLIE_ID)
        token = str(order.tracking_token)
        page = self.client.get(f"/ophaalpunt/bedankt/{token}/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(page.status_code, 200)
        self.assertTemplateUsed(page, "kassa/qr_thanks.html")
        self.assertTemplateNotUsed(page, "webshop/confirmation.html")
        self.assertContains(page, "Betaald")

    def test_bedankpagina_onbekend_token_404(self) -> None:
        resp = self.client.get(f"/ophaalpunt/bedankt/{uuid4()}/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 404)


@override_settings(ALLOWED_HOSTS=["*"], MOLLIE_API_KEY="test_mock_key", RATELIMIT_ENABLE=False)
class SelfServicePickupPriceConsistencyTests(TwoTenantTestCase):
    """Getoonde == afgerekend: de default-categorie-prijs, niet hardcoded retail."""

    _MOLLIE_ID = "tr_selfservice_price_1"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.selfservice_pickup_enabled = True
        self.tenant.save(update_fields=["mollie_api_key", "selfservice_pickup_enabled"])
        # Default = een NIET-retail categorie met een afwijkende prijs.
        self.price_category.is_default = False
        self.price_category.save(update_fields=["is_default"])
        self.ophaal_cat = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="ophaal",
            name="Ophaal",
            is_default=True,
            display_incl_vat=True,
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        # retail-prijs mag NIET gebruikt worden; de default-categorie-prijs wel.
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("9.99")
        )
        ProductPrice.objects.create(
            product=self.product, category=self.ophaal_cat, price=Decimal("3.00")
        )

    @patch("payments.services.MollieClient")
    def test_order_rekent_default_categorie_prijs_af(self, mock_cls: MagicMock) -> None:
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock(self._MOLLIE_ID)
        mock_cls.return_value = client
        resp = self.client.post(
            _CHECKOUT_URL,
            data=json.dumps({"lines": [{"product_id": self.product.pk, "quantity": 1}]}),
            content_type="application/json",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(resp.status_code, 200)
        order = Order.objects.for_tenant(self.tenant).get(pk=resp.json()["order_id"])
        # 3.00 (default-categorie) + 9% laag-BTW = 3.27, NIET op basis van retail 9.99.
        self.assertEqual(order.total, Decimal("3.27"))


@override_settings(ALLOWED_HOSTS=["*"], MOLLIE_API_KEY="test_mock_key", RATELIMIT_ENABLE=False)
class SelfServicePickupSecurityTests(TwoTenantTestCase):
    """Opt-in-404, Turnstile, prijs-manipulatie, tenant-isolatie, idempotentie."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _enable(self) -> None:
        self.tenant.selfservice_pickup_enabled = True
        self.tenant.save(update_fields=["selfservice_pickup_enabled"])

    def _post(self, payload: dict[str, Any]) -> Any:
        return self.client.post(
            _CHECKOUT_URL,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.TENANT_DOMAIN,
        )

    def test_optin_uit_get_pagina_404(self) -> None:
        resp = self.client.get(_PAGE_URL, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 404)

    def test_optin_uit_post_404(self) -> None:
        resp = self._post({"lines": [{"product_id": self.product.pk, "quantity": 1}]})
        self.assertEqual(resp.status_code, 404)

    def test_optin_aan_get_pagina_200(self) -> None:
        self._enable()
        resp = self.client.get(_PAGE_URL, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)

    def test_pagina_laadt_botcontrole_hulp_voor_het_afrekenscript(self) -> None:
        """Afrekenen wacht op het Turnstile-token via TurnstileRetry (Korenschoof, 21 nov 2026)."""
        self._enable()
        html = self.client.get(_PAGE_URL, HTTP_HOST=self.TENANT_DOMAIN).content.decode()
        self.assertIn("js/webshop/turnstile-retry.js", html)
        self.assertLess(
            html.index("js/webshop/turnstile-retry.js"),
            html.index("js/webshop/selfservice_pickup.js"),
        )

    @override_settings(TURNSTILE_SECRET_KEY="secret")
    def test_ontbrekend_turnstile_token_geweigerd(self) -> None:
        self._enable()
        resp = self._post({"lines": [{"product_id": self.product.pk, "quantity": 1}]})
        self.assertEqual(resp.status_code, 403)

    @patch("payments.services.MollieClient")
    def test_prijs_manipulatie_via_client_genegeerd(self, mock_cls: MagicMock) -> None:
        self._enable()
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock("tr_pricemanip")
        mock_cls.return_value = client
        resp = self._post(
            {
                "lines": [{"product_id": self.product.pk, "quantity": 2}],
                "total": "0.01",
                "amount": "0.01",
            }
        )
        self.assertEqual(resp.status_code, 200)
        order = Order.objects.for_tenant(self.tenant).get(pk=resp.json()["order_id"])
        self.assertEqual(order.total, Decimal("6.54"))  # 2 x 3.00 + 9%, niet 0.01

    def test_kassa_only_product_400(self) -> None:
        self._enable()
        kassa = Product.objects.create(
            tenant=self.tenant,
            name="Kassa-only",
            is_active=True,
            vat_category=self.vat_laag,
            hide_from_webshop=True,
        )
        resp = self._post({"lines": [{"product_id": kassa.pk, "quantity": 1}]})
        self.assertEqual(resp.status_code, 400)

    def test_cross_tenant_product_400(self) -> None:
        self._enable()
        other = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            is_active=True,
            vat_category=self.other_vat_laag,
        )
        resp = self._post({"lines": [{"product_id": other.pk, "quantity": 1}]})
        self.assertEqual(resp.status_code, 400)

    @patch("payments.services.MollieClient")
    def test_idempotent_zelfde_key_zelfde_order(self, mock_cls: MagicMock) -> None:
        self._enable()
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock("tr_idem")
        mock_cls.return_value = client
        key = str(uuid4())
        payload = {
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "idempotency_key": key,
        }
        first = self._post(payload)
        second = self._post(payload)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.json()["order_id"], second.json()["order_id"])
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(client.payments.create.call_count, 1)
