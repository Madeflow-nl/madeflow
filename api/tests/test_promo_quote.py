"""POST /api/promo/quote/: publiek, zonder verbruik, met ratelimit en één tekst voor ongeldig."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from products.models import Product, ProductPrice
from promotions.models import PromoCode, PromoRedemption
from promotions.services.quote import PROMO_SOLD_OUT, PROMO_UNKNOWN

URL = "/api/promo/quote/"


@override_settings(ALLOWED_HOSTS=["*"])
class PromoQuoteViewTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient(HTTP_HOST=self.TENANT_DOMAIN)
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.reward = self._product("Tarwebloem", "12.16", variant_name="5 kg")
        self.brood = self._product("Rijsmandje", "22.94")  # 25,00 incl.
        self.promo = PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=self.reward,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )

    def _product(self, naam: str, excl: str, **velden: Any) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag, **velden
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal(excl)
        )
        return product

    def _post(self, quantity: int = 2, code: str = "graanbroeders5", **extra: Any) -> Any:
        body = {"code": code, "lines": [{"product_id": self.brood.pk, "quantity": quantity}]}
        body.update(extra)
        return self.api.post(URL, body, format="json")

    def test_applied(self) -> None:
        response = self._post()
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "toegepast")
        self.assertEqual(body["code"], "GRAANBROEDERS5")
        self.assertEqual(body["product"], "Tarwebloem (5 kg)")
        self.assertEqual(body["normal_price"], "13.25")
        self.assertEqual(body["shortfall"], "0.00")
        self.assertEqual(body["quantity"], 1)

    def test_applied_reports_the_reward_quantity(self) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(reward_quantity=2)
        body = self._post().json()
        self.assertEqual((body["quantity"], body["product"]), (2, "2× Tarwebloem (5 kg)"))
        self.assertEqual(body["normal_price"], "26.50")

    def test_below_threshold_shows_difference(self) -> None:
        body = self._post(quantity=1).json()
        self.assertEqual(body["status"], "onder_drempel")
        self.assertEqual(body["shortfall"], "25.00")
        self.assertEqual(
            body["message"],
            "Nog € 25 tot je gratis Tarwebloem (5 kg). Vanaf € 50 krijg je hem cadeau.",
        )

    def test_unknown_reveals_nothing(self) -> None:
        body = self._post(code="BESTAATNIET").json()
        self.assertEqual(body["status"], "onbekend")
        self.assertEqual(body["message"], PROMO_UNKNOWN)
        self.assertIsNone(body["product"] or None)
        self.assertIsNone(body["threshold"])

    def test_email_is_ignored_so_nothing_leaks(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        line = OrderLine.objects.create(
            order=order, product=self.reward, quantity=1, unit_price=0, total_price=0
        )
        PromoRedemption.objects.create(
            tenant=self.tenant, promo=self.promo, order=order, order_line=line, email="a@b.nl"
        )
        self.assertEqual(self._post(email="a@b.nl").json()["status"], "toegepast")

    def test_sold_out(self) -> None:
        Product.objects.filter(pk=self.reward.pk).update(is_active=False)
        self.assertEqual(self._post().json()["message"], PROMO_SOLD_OUT)

    def test_empty_basket_with_free_code_and_post_flag(self) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(
            min_amount_incl=Decimal("0"), allows_post=False
        )
        body = self.api.post(URL, {"code": "GRAANBROEDERS5", "lines": []}, format="json").json()
        self.assertEqual(body["status"], "toegepast")
        self.assertIs(body["allows_post"], False)
        self.assertIsNone(self._post(code="BESTAATNIET").json()["allows_post"])

    def test_product_of_other_tenant_is_400_without_price(self) -> None:
        other = Product.objects.create(tenant=self.other_tenant, name="Ander", is_active=True)
        response = self.api.post(
            URL,
            {"code": "GRAANBROEDERS5", "lines": [{"product_id": other.pk, "quantity": 1}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("price", str(response.json()).lower())

    def test_get_is_not_allowed(self) -> None:
        self.assertEqual(self.api.get(URL).status_code, 405)

    def test_quote_consumes_nothing(self) -> None:
        self._post()
        self.assertFalse(PromoRedemption.objects.exists())

    def test_query_count_does_not_grow_with_lines(self) -> None:
        extra = [self._product(f"Brood {i}", "1.00") for i in range(5)]
        lines = [{"product_id": p.pk, "quantity": 1} for p in [self.brood, *extra]]
        self.api.post(URL, {"code": "GRAANBROEDERS5", "lines": lines[:1]}, format="json")  # warm
        with CaptureQueriesContext(connection) as one:
            self.api.post(URL, {"code": "GRAANBROEDERS5", "lines": lines[:1]}, format="json")
        self.assertLessEqual(len(one.captured_queries), 8)
        with self.assertNumQueries(len(one.captured_queries)):
            self.api.post(URL, {"code": "GRAANBROEDERS5", "lines": lines}, format="json")

    @override_settings(RATELIMIT_ENABLE=True)
    def test_ratelimit_blocks_after_thirty_per_minute(self) -> None:
        cache.clear()
        for _ in range(30):
            self.assertEqual(self._post(code="RADEN").status_code, 200)
        # django-ratelimit block=True geeft projectbreed 403 (zie test_webshop_herroeping).
        self.assertEqual(self._post(code="RADEN").status_code, 403)
