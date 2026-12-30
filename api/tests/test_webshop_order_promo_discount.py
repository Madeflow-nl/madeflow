"""Checkout-API met een kortingscode: korting in het order-totaal, sats alleen met bitcoin."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from api.tests._base import OrderCreateEndpointTestBase
from orders.models import Order
from promotions.models import PromoCode, PromoRedemption
from promotions.services.redemption import PROMO_ONLY_NEEDS_PRODUCT


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class DiscountCheckoutTests(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])

    def _code(self, kind: str, **fields: Any) -> PromoCode:
        return PromoCode.objects.create(
            tenant=self.tenant,
            code="NODERUNNERS",
            kind=kind,
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=60),
            is_active=True,
            **fields,
        )

    def _post(self, **extra: Any) -> Any:
        data = self._pickup_order_data()  # 2 x brood van 5,45 incl. = 10,90
        data["promo_code"] = "noderunners"
        data.update(extra)
        return self.client.post("/api/orders/", data, format="json")

    def test_euro_discount_lowers_the_total(self, _t: MagicMock) -> None:
        self._code(PromoCode.KIND_EUR, discount_amount=Decimal("2.10"))
        response = self._post()
        self.assertEqual(response.status_code, 201, response.json())
        order = Order.objects.get(pk=response.json()["order_id"])
        self.assertEqual(order.total, Decimal("8.80"))
        self.assertEqual(PromoRedemption.objects.get(order=order).discount_incl, Decimal("2.10"))

    def test_sats_code_without_bitcoin_does_not_block_the_order(self, _t: MagicMock) -> None:
        """Koude blik 17 nov (2): onder en boven de drempel telt de code niet mee, wel een order."""
        for drempel in ("0", "50"):
            with self.subTest(drempel=drempel):
                PromoCode.objects.filter(tenant=self.tenant).delete()
                self._code(PromoCode.KIND_SATS, discount_sats=2100)
                PromoCode.objects.filter(tenant=self.tenant).update(min_amount_incl=drempel)
                response = self._post()
                self.assertEqual(response.status_code, 201, response.json())
                order = Order.objects.get(pk=response.json()["order_id"])
                self.assertEqual(order.total, Decimal("10.90"))
                self.assertFalse(PromoRedemption.objects.filter(order=order).exists())

    def test_sats_code_without_bitcoin_skips_the_code_rules(self, _t: MagicMock) -> None:
        """Maximum bereikt of alleen afhalen: een code die niet meetelt, blokkeert niets."""
        self._code(PromoCode.KIND_SATS, discount_sats=2100)
        PromoCode.objects.filter(tenant=self.tenant).update(max_uses=1)
        PromoRedemption.objects.create(
            tenant=self.tenant,
            promo=PromoCode.objects.get(tenant=self.tenant),
            order=Order.objects.create(
                tenant=self.tenant,
                customer=self.existing_customer,
                order_date=timezone.now(),
                total=0,
            ),
            email="eerder@example.com",
        )
        response = self._post()
        self.assertEqual(response.status_code, 201, response.json())

    def test_discount_code_alone_needs_a_product(self, _t: MagicMock) -> None:
        self._code(PromoCode.KIND_EUR, discount_amount=Decimal("2.10"))
        response = self._post(lines=[])
        self.assertEqual(response.status_code, 400)
        self.assertIn(PROMO_ONLY_NEEDS_PRODUCT, str(response.json()))
        self.assertFalse(Order.objects.exists())

    def test_percentage_counts_text_fee_and_options_in_quote_and_order(self, _t: MagicMock) -> None:
        """Koude blik 17 nov, 2e ronde, punt 3: getoond = gerekend, ook met tekst en optie.

        10% op een taart van € 20 met € 2,50 tekst: quote en order beide € 2,25. Met een
        optie van € 1,09 erbij beide € 2,36; de drempel telt hetzelfde bedrag.
        """
        from products.models import Product, ProductOption, ProductPrice

        taart = Product.objects.create(
            tenant=self.tenant,
            name="Taart",
            sku="TA001",
            is_active=True,
            vat_category=self.vat_laag,
            allows_custom_text=True,
            custom_text_fee=Decimal("2.29"),  # excl.; 2,50 incl.
        )
        ProductPrice.objects.create(product=taart, category=self.retail, price=Decimal("18.35"))
        optie = ProductOption.objects.create(
            product=taart, name="Slagroom", price_adjustment=Decimal("1.00")
        )
        self._code(PromoCode.KIND_PCT, discount_percentage=Decimal("10"))

        def quote(extra: dict[str, Any]) -> Any:
            line = {"product_id": taart.pk, "quantity": 1, **extra}
            body = {"code": "NODERUNNERS", "lines": [line], "payment_method": "cod"}
            return self.client.post("/api/promo/quote/", body, format="json").json()

        def order(extra: dict[str, Any], email: str) -> Order:
            line = {"product_id": taart.pk, "quantity": 1, **extra}
            response = self._post(lines=[line], customer_email=email)
            self.assertEqual(response.status_code, 201, response.json())
            return Order.objects.get(pk=response.json()["order_id"])

        tekst = {"has_custom_text": True}
        self.assertEqual(quote(tekst)["discount"], "2.25")
        placed = order({"custom_text": "Hoera"}, "a@example.com")
        self.assertEqual(PromoRedemption.objects.get(order=placed).discount_incl, Decimal("2.25"))

        beide = {"has_custom_text": True, "selected_option_ids": [optie.pk]}
        self.assertEqual(quote(beide)["discount"], "2.36")
        placed = order({"custom_text": "Hoera", "selected_option_ids": [optie.pk]}, "b@example.com")
        self.assertEqual(PromoRedemption.objects.get(order=placed).discount_incl, Decimal("2.36"))

        PromoCode.objects.filter(tenant=self.tenant).update(min_amount_incl=Decimal("22.00"))
        self.assertEqual(quote({})["status"], "onder_drempel")
        self.assertEqual(quote(tekst)["status"], "toegepast")
