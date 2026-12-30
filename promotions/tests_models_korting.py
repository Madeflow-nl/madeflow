"""Soort korting op een actiecode: elke soort draagt precies zijn eigen velden (model + database)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order
from products.models import Product
from promotions.models import PromoCode, PromoRedemption


class PromoCodeKindTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(tenant=self.tenant, name="Tarwebloem 5 kg")

    def promo(self, kind: str = PromoCode.KIND_EUR, **overrides: object) -> PromoCode:
        fields: dict[str, object] = {
            "tenant": self.tenant,
            "code": "NODERUNNERS",
            "kind": kind,
            "reward_product": None,
            "min_amount_incl": Decimal("0.00"),
            "starts_at": timezone.now(),
            "ends_at": timezone.now() + timedelta(days=30),
        }
        fields.update(overrides)
        return PromoCode(**fields)

    def assert_refused(self, promo: PromoCode, field: str) -> None:
        with self.assertRaises(ValidationError) as ctx:
            promo.save()
        self.assertIn(field, ctx.exception.message_dict)

    def assert_refused_by_database(self, promo: PromoCode) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            PromoCode.objects.bulk_create([promo])

    def test_existing_gift_code_defaults_to_kind_product(self) -> None:
        promo = self.promo(kind=PromoCode.KIND_PRODUCT, reward_product=self.product)
        default_code = PromoCode(
            tenant=self.tenant,
            code="GRAAN5",
            reward_product=self.product,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=30),
        )
        self.assertEqual(default_code.kind, PromoCode.KIND_PRODUCT)
        promo.save()
        promo.refresh_from_db()
        self.assertEqual(promo.kind, PromoCode.KIND_PRODUCT)
        self.assertFalse(promo.is_discount)

    def test_each_discount_kind_is_valid_with_its_own_field(self) -> None:
        cases: dict[str, dict[str, object]] = {
            PromoCode.KIND_EUR: {"discount_amount": Decimal("2.10")},
            PromoCode.KIND_PCT: {"discount_percentage": Decimal("5")},
            PromoCode.KIND_SATS: {"discount_sats": 2100},
        }
        for index, (kind, extra) in enumerate(cases.items()):
            with self.subTest(kind=kind):
                promo = self.promo(kind, code=f"CODE{index}AB", **extra)
                promo.save()
                self.assertTrue(promo.is_discount)

    def test_gift_code_without_product_is_still_refused(self) -> None:
        self.assert_refused(self.promo(PromoCode.KIND_PRODUCT), "reward_product")
        self.assert_refused_by_database(self.promo(PromoCode.KIND_PRODUCT))

    def test_gift_code_with_an_amount_is_refused(self) -> None:
        promo = self.promo(
            PromoCode.KIND_PRODUCT, reward_product=self.product, discount_amount=Decimal("1")
        )
        self.assert_refused(promo, "discount_amount")
        self.assert_refused_by_database(promo)

    def test_euro_code_needs_a_positive_amount(self) -> None:
        for amount in (None, Decimal("0"), Decimal("-1.00")):
            with self.subTest(amount=amount):
                promo = self.promo(PromoCode.KIND_EUR, discount_amount=amount)
                self.assert_refused(promo, "discount_amount")
                self.assert_refused_by_database(promo)

    def test_percentage_must_be_above_zero_and_at_most_hundred(self) -> None:
        for pct in (None, Decimal("0"), Decimal("150"), Decimal("-5")):
            with self.subTest(pct=pct):
                promo = self.promo(PromoCode.KIND_PCT, discount_percentage=pct)
                self.assert_refused(promo, "discount_percentage")
                self.assert_refused_by_database(promo)
        self.promo(PromoCode.KIND_PCT, discount_percentage=Decimal("100")).save()

    def test_sats_code_without_sats_is_refused(self) -> None:
        for sats in (None, 0):
            with self.subTest(sats=sats):
                promo = self.promo(PromoCode.KIND_SATS, discount_sats=sats)
                self.assert_refused(promo, "discount_sats")
                self.assert_refused_by_database(promo)

    def test_discount_code_with_a_reward_or_a_second_amount_is_refused(self) -> None:
        with_product = self.promo(
            PromoCode.KIND_SATS, discount_sats=2100, reward_product=self.product
        )
        self.assert_refused(with_product, "reward_product")
        self.assert_refused_by_database(with_product)
        two_amounts = self.promo(
            PromoCode.KIND_EUR, discount_amount=Decimal("2.10"), discount_sats=2100
        )
        self.assert_refused(two_amounts, "discount_sats")
        self.assert_refused_by_database(two_amounts)

    def test_unknown_kind_is_refused(self) -> None:
        promo = self.promo("gratis", discount_amount=Decimal("1"))
        self.assert_refused(promo, "kind")
        self.assert_refused_by_database(promo)


class PromoRedemptionDiscountTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.promo = PromoCode.objects.create(
            tenant=self.tenant,
            code="NODERUNNERS",
            kind=PromoCode.KIND_SATS,
            discount_sats=2100,
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=30),
        )
        self.order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )

    def test_discount_redemption_has_no_line_and_freezes_amount_and_rate(self) -> None:
        redemption = PromoRedemption.objects.create(
            tenant=self.tenant,
            promo=self.promo,
            order=self.order,
            email="anne@example.com",
            discount_incl=Decimal("1.87"),
            discount_sats=2100,
            btc_eur_rate=Decimal("89123.45"),
        )
        redemption.refresh_from_db()
        self.assertIsNone(redemption.order_line_id)
        self.assertEqual(redemption.discount_incl, Decimal("1.87"))
        self.assertEqual(redemption.discount_sats, 2100)
        self.assertEqual(redemption.btc_eur_rate, Decimal("89123.45"))

    def test_gift_redemption_defaults_to_no_discount(self) -> None:
        redemption = PromoRedemption(
            tenant=self.tenant, promo=self.promo, order=self.order, email="anne@example.com"
        )
        self.assertEqual(redemption.discount_incl, Decimal("0"))
        self.assertIsNone(redemption.discount_sats)

    def test_negative_discount_is_refused(self) -> None:
        redemption = PromoRedemption(
            tenant=self.tenant,
            promo=self.promo,
            order=self.order,
            email="anne@example.com",
            discount_incl=Decimal("-0.01"),
        )
        with self.assertRaises(ValidationError) as ctx:
            redemption.save()
        self.assertIn("discount_incl", ctx.exception.message_dict)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PromoRedemption.objects.bulk_create([redemption])


class GiftProductTests(FrozenTimeMixin, TwoTenantTestCase):
    def test_discount_code_has_no_gift_product(self) -> None:
        promo = PromoCode(tenant=self.tenant, kind=PromoCode.KIND_EUR, discount_amount=Decimal("1"))
        with self.assertRaises(ValueError):
            promo.gift_product()

    def test_gift_code_returns_its_product(self) -> None:
        product = Product.objects.create(tenant=self.tenant, name="Tarwebloem 5 kg")
        promo = PromoCode(tenant=self.tenant, reward_product=product)
        self.assertEqual(promo.gift_product(), product)
