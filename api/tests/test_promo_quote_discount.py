"""POST /api/promo/quote/ met een kortingscode: bedrag, sats per betaalmethode, onbekende methode 400."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from products.models import Product, ProductPrice
from promotions.models import PromoCode

URL = "/api/promo/quote/"
RATE = "promotions.services.quote_discount.eur_rate"


@override_settings(ALLOWED_HOSTS=["*"])
class PromoQuoteDiscountViewTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient(HTTP_HOST=self.TENANT_DOMAIN)
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Rijsmandje", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(  # 25,00 incl.
            product=self.brood, category=self.price_category, price=Decimal("22.94")
        )
        PromoCode.objects.create(
            tenant=self.tenant,
            code="NODERUNNERS",
            kind=PromoCode.KIND_SATS,
            discount_sats=2100,
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )

    def _post(self, **extra: Any) -> Any:
        body = {"code": "noderunners", "lines": [{"product_id": self.brood.pk, "quantity": 1}]}
        body.update(extra)
        return self.api.post(URL, body, format="json")

    @patch(RATE, return_value=Decimal("89123.45"))
    def test_sats_with_bitcoin(self, _rate: MagicMock) -> None:
        body = self._post(payment_method="bitcoin").json()
        self.assertEqual(body["status"], "toegepast")
        self.assertEqual(
            (body["kind"], body["discount"], body["discount_sats"]), ("sats", "1.87", 2100)
        )
        self.assertIs(body["applies"], True)

    @patch(RATE)
    def test_sats_without_bitcoin_shows_zero(self, rate: MagicMock) -> None:
        body = self._post(payment_method="mollie").json()
        self.assertEqual(body["status"], "andere_betaalmethode")
        self.assertEqual(body["discount"], "0.00")
        self.assertIs(body["applies"], False)
        self.assertEqual(self._post().json()["status"], "andere_betaalmethode")
        rate.assert_not_called()

    @patch(RATE)
    def test_unknown_method_is_400_without_rate_lookup(self, rate: MagicMock) -> None:
        response = self._post(payment_method="dogecoin")
        self.assertEqual(response.status_code, 400)
        rate.assert_not_called()

    def test_euro_code(self) -> None:
        PromoCode.objects.create(
            tenant=self.tenant,
            code="EURO",
            kind=PromoCode.KIND_EUR,
            discount_amount=Decimal("2.10"),
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )
        body = self._post(code="EURO", payment_method="mollie").json()
        self.assertEqual((body["status"], body["discount"]), ("toegepast", "2.10"))
        self.assertIsNone(body["product"] or None)

    @patch(RATE)
    def test_link_quote_with_empty_basket_reports_kind_without_gift(self, rate: MagicMock) -> None:
        """De deellink quote met een lege mand: ``kind`` zegt korting, nooit een cadeau.

        promo-link.js zet een kortingscode daardoor in het codeveld in plaats van in het
        mandje, ook als de actie op is (koude blik 17 nov, 2e ronde, punt 1).
        """
        body = self.api.post(URL, {"code": "NODERUNNERS", "lines": []}, format="json").json()
        self.assertEqual((body["status"], body["kind"]), ("andere_betaalmethode", "sats"))
        self.assertEqual((body["product_id"], body["product"]), (None, ""))
        with patch("promotions.services.quote.promo_max_reached", return_value=True):
            body = self.api.post(URL, {"code": "NODERUNNERS", "lines": []}, format="json").json()
        self.assertEqual((body["status"], body["kind"]), ("op", "sats"))
        rate.assert_not_called()
