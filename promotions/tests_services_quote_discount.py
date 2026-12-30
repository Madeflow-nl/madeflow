"""Quote van een kortingscode: bedrag per soort, sats alleen bij bitcoin, koers fail-closed."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone, translation

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from products.models import Product, ProductPrice
from promotions.models import PromoCode
from promotions.services.quote import (
    PROMO_UNKNOWN,
    STATUS_APPLIED,
    STATUS_BELOW_THRESHOLD,
    STATUS_UNKNOWN,
    PromoQuote,
    build_promo_quote,
)
from promotions.services.quote_discount import (
    STATUS_OTHER_METHOD,
    STATUS_RATE_UNKNOWN,
    build_discount_quote,
    sats_need_bitcoin,
)

RATE = "promotions.services.quote_discount.eur_rate"


class DiscountQuoteTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        for tenant in (self.tenant, self.other_tenant):
            tenant.promo_codes_enabled = True
            tenant.save(update_fields=["promo_codes_enabled"])

    def promo(self, kind: str, code: str = "NODERUNNERS", **fields: object) -> PromoCode:
        values: dict[str, object] = {
            "tenant": self.tenant,
            "code": code,
            "kind": kind,
            "min_amount_incl": Decimal("0"),
            "starts_at": timezone.now() - timedelta(days=1),
            "ends_at": timezone.now() + timedelta(days=30),
            "is_active": True,
        }
        values.update(fields)
        return PromoCode.objects.create(**values)

    def quote(self, code: str, subtotal: str, method: str | None = None) -> PromoQuote:
        return build_promo_quote(
            tenant=self.tenant,
            code=code,
            subtotal_incl=Decimal(subtotal),
            price_category=self.price_category,
            payment_method=method,
        )

    def test_euro_and_percentage_apply_for_every_method(self) -> None:
        self.promo(PromoCode.KIND_EUR, "EURO", discount_amount=Decimal("2.10"))
        self.promo(PromoCode.KIND_PCT, "PROCENT", discount_percentage=Decimal("5"))
        for method in (None, "mollie", "bitcoin", "cod"):
            with self.subTest(method=method):
                euro = self.quote("EURO", "37.40", method)
                pct = self.quote("procent", "37.40", method)
                self.assertEqual(
                    (euro.status, euro.discount_incl), (STATUS_APPLIED, Decimal("2.10"))
                )
                self.assertEqual((pct.status, pct.discount_incl), (STATUS_APPLIED, Decimal("1.87")))
                self.assertTrue(euro.applies)
                self.assertEqual(euro.kind, PromoCode.KIND_EUR)
                self.assertEqual(euro.message, "EURO toegepast: € 2,10 korting")

    def test_threshold_counts_for_discounts_too(self) -> None:
        self.promo(PromoCode.KIND_EUR, discount_amount=Decimal("5"), min_amount_incl=Decimal("50"))
        quote = self.quote("NODERUNNERS", "37.40")
        self.assertEqual(quote.status, STATUS_BELOW_THRESHOLD)
        self.assertEqual(quote.discount_incl, Decimal("0"))
        self.assertEqual(quote.shortfall_incl, Decimal("12.60"))
        self.assertFalse(quote.applies)
        self.assertEqual(
            quote.message, "Nog € 12,60 tot je korting met NODERUNNERS. Die geldt vanaf € 50."
        )

    @patch(RATE, return_value=Decimal("89123.45"))
    def test_sats_with_bitcoin_gives_euro_and_sats(self, rate: MagicMock) -> None:
        self.promo(PromoCode.KIND_SATS, discount_sats=2100)
        quote = self.quote("NODERUNNERS", "37.40", "bitcoin")
        self.assertEqual(quote.status, STATUS_APPLIED)
        self.assertEqual((quote.discount_incl, quote.discount_sats), (Decimal("1.87"), 2100))
        self.assertTrue(quote.applies)
        rate.assert_called_once_with(self.tenant)

    @patch(RATE)
    def test_sats_with_another_or_no_method_gives_nothing(self, rate: MagicMock) -> None:
        self.promo(PromoCode.KIND_SATS, discount_sats=2100)
        for method in (None, "", "mollie", "on_account"):
            with self.subTest(method=method):
                quote = self.quote("NODERUNNERS", "37.40", method)
                self.assertEqual(quote.status, STATUS_OTHER_METHOD)
                self.assertEqual(quote.discount_incl, Decimal("0"))
                self.assertEqual(quote.discount_sats, 2100)
                self.assertFalse(quote.applies)
                self.assertEqual(quote.message, "Geldt bij betalen met bitcoin.")
        rate.assert_not_called()

    @patch(RATE, return_value=None)
    def test_sats_without_rate_is_unavailable(self, _rate: MagicMock) -> None:
        self.promo(PromoCode.KIND_SATS, discount_sats=2100)
        quote = self.quote("NODERUNNERS", "37.40", "bitcoin")
        self.assertEqual(quote.status, STATUS_RATE_UNKNOWN)
        self.assertEqual(quote.discount_incl, Decimal("0"))
        self.assertFalse(quote.applies)
        self.assertEqual(
            quote.message, "Bitcoin-korting is nu niet beschikbaar, probeer het later."
        )

    def test_discount_never_exceeds_the_products(self) -> None:
        self.promo(PromoCode.KIND_EUR, discount_amount=Decimal("50"))
        self.assertEqual(self.quote("NODERUNNERS", "3.00").discount_incl, Decimal("3.00"))

    def test_unknown_expired_and_other_tenant_look_the_same(self) -> None:
        self.promo(
            PromoCode.KIND_EUR,
            "VERLOPEN",
            discount_amount=Decimal("1"),
            starts_at=timezone.now() - timedelta(days=10),
            ends_at=timezone.now() - timedelta(days=1),
        )
        self.promo(
            PromoCode.KIND_EUR, "ANDER", discount_amount=Decimal("1"), tenant=self.other_tenant
        )
        for code in ("BESTAATNIET", "VERLOPEN", "ANDER"):
            with self.subTest(code=code):
                quote = self.quote(code, "37.40", "bitcoin")
                self.assertEqual((quote.status, quote.message), (STATUS_UNKNOWN, PROMO_UNKNOWN))
                self.assertIsNone(quote.discount_incl)

    def test_euro_quote_needs_no_more_queries_than_a_gift_quote(self) -> None:
        reward = Product.objects.create(
            tenant=self.tenant, name="Tarwebloem", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=reward, category=self.price_category, price=Decimal("1")
        )
        self.promo(PromoCode.KIND_PRODUCT, "CADEAU", reward_product=reward)
        self.promo(PromoCode.KIND_EUR, "EURO", discount_amount=Decimal("2.10"))
        with CaptureQueriesContext(connection) as gift:
            self.quote("CADEAU", "37.40")
        with CaptureQueriesContext(connection) as euro:
            self.quote("EURO", "37.40", "mollie")
        self.assertLessEqual(len(euro.captured_queries), len(gift.captured_queries))

    def test_gift_quote_reports_its_kind(self) -> None:
        reward = Product.objects.create(
            tenant=self.tenant, name="Tarwebloem", is_active=True, vat_category=self.vat_laag
        )
        promo = self.promo(PromoCode.KIND_PRODUCT, "CADEAU", reward_product=reward)
        quote = self.quote("CADEAU", "37.40")
        self.assertEqual(quote.kind, PromoCode.KIND_PRODUCT)
        self.assertIsNone(quote.discount_incl)
        self.assertEqual(promo.kind, quote.kind)

    def test_build_discount_quote_refuses_a_gift_code(self) -> None:
        reward = Product.objects.create(tenant=self.tenant, name="Tarwebloem")
        promo = self.promo(PromoCode.KIND_PRODUCT, "CADEAU", reward_product=reward)
        with self.assertRaises(ValueError):
            build_discount_quote(self.tenant, promo, Decimal("10"), None)

    @patch(RATE)
    def test_messages_follow_the_language(self, _rate: MagicMock) -> None:
        self.promo(PromoCode.KIND_SATS, discount_sats=2100)
        expected = {
            "en": "Applies when you pay with bitcoin.",
            "de": "Gilt bei Zahlung mit Bitcoin.",
            "fr": "Valable pour un paiement en bitcoin.",
        }
        for taal, tekst in expected.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(self.quote("NODERUNNERS", "37.40", "mollie").message, tekst)

    def test_only_sats_need_bitcoin(self) -> None:
        sats = PromoCode(kind=PromoCode.KIND_SATS, discount_sats=2100)
        euro = PromoCode(kind=PromoCode.KIND_EUR, discount_amount=Decimal("1"))
        self.assertTrue(sats_need_bitcoin(sats, "mollie"))
        self.assertTrue(sats_need_bitcoin(sats, None))
        self.assertFalse(sats_need_bitcoin(sats, "bitcoin"))
        self.assertFalse(sats_need_bitcoin(euro, "mollie"))
