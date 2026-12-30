"""Kortingscode inwisselen bij het plaatsen: bevroren in de regels, sats alleen met bitcoin."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_status import OrderStatusService
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice
from promotions.models import PromoCode, PromoRedemption
from promotions.services.discount import PROMO_RATE_UNAVAILABLE
from promotions.services.quote import PROMO_MAX_REACHED, PROMO_UNKNOWN, PROMO_USED
from promotions.services.redemption import (
    PromoError,
    PromoRedemptionInput,
    prepare_promo_redemption,
)
from promotions.services.redemption_discount import redeem_discount_into_order

RATE = "promotions.services.redemption_discount.eur_rate"


class DiscountOpzet(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.brood = self._product("Desem", "12.50")
        self.koek = self._product("Speculaas", "6.20")
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def _product(self, naam: str, incl: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=incl_to_excl(Decimal(incl), self.vat_laag.rate),
        )
        return product

    def _code(self, kind: str, code: str = "NODERUNNERS", **fields: Any) -> PromoCode:
        values: dict[str, Any] = {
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

    def _prepare(
        self, code: str = "NODERUNNERS", method: str = "bitcoin", email: str = "anne@example.com"
    ) -> PromoRedemptionInput:
        prepared = prepare_promo_redemption(self.tenant, code, email, payment_method=method)
        assert prepared is not None
        return prepared

    def _bestel(self, promo: PromoRedemptionInput | None, method: str = "bitcoin") -> Order:
        order, _token = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(product_id=self.brood.pk, quantity=2),
                OrderLineInput(product_id=self.koek.pk, quantity=2),
            ],  # 25,00 + 12,40 = 37,40
            fulfilment_type="pickup",
            payment_method=method,
            tenant=self.tenant,
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=self.location,
            promo=promo,
        )
        return order


class DiscountRedemptionTests(DiscountOpzet):
    def test_euro_and_percentage_are_frozen_in_the_lines(self) -> None:
        self._code(PromoCode.KIND_EUR, "EURO", discount_amount=Decimal("2.10"))
        self._code(PromoCode.KIND_PCT, "PROCENT", discount_percentage=Decimal("5"))
        for code, method, korting in (("EURO", "mollie", "2.10"), ("PROCENT", "cod", "1.87")):
            with self.subTest(code=code):
                order = self._bestel(self._prepare(code, method, f"{code}@example.com"), method)
                self.assertEqual(order.total, Decimal("37.40") - Decimal(korting))
                lines = list(order.lines.all())
                self.assertEqual(sum(line.promo_discount for line in lines), Decimal(korting))
                redemption = PromoRedemption.objects.get(order=order)
                self.assertIsNone(redemption.order_line_id)
                self.assertEqual(redemption.discount_incl, Decimal(korting))
                self.assertIsNone(redemption.btc_eur_rate)

    @patch(RATE, return_value=Decimal("89123.45"))
    def test_sats_with_bitcoin_freezes_amount_sats_and_rate(self, _rate: MagicMock) -> None:
        promo = self._code(PromoCode.KIND_SATS, discount_sats=2100)
        order = self._bestel(self._prepare())
        self.assertEqual(order.total, Decimal("35.53"))
        redemption = PromoRedemption.objects.get(order=order)
        self.assertEqual(
            (redemption.discount_incl, redemption.discount_sats, redemption.btc_eur_rate),
            (Decimal("1.87"), 2100, Decimal("89123.45")),
        )
        log = ActivityLog.objects.get(
            tenant=self.tenant, action="promo_redeemed", target_id=str(promo.pk)
        )
        self.assertEqual(log.changes["discount_incl"], "1.87")
        self.assertEqual(log.changes["discount_sats"], 2100)
        self.assertEqual(log.changes["btc_eur_rate"], "89123.45000000")

    @patch(RATE, return_value=Decimal("89123.45"))
    def test_sats_without_bitcoin_does_not_count_and_never_blocks(self, rate: MagicMock) -> None:
        """Koude blik 17 nov (2): sats zonder bitcoin telt niet mee, de order gaat gewoon door."""
        self._code(PromoCode.KIND_SATS, discount_sats=2100)
        for method in ("mollie", "on_account", "cod", None):
            with self.subTest(method=method):
                self.assertIsNone(
                    prepare_promo_redemption(
                        self.tenant, "NODERUNNERS", "anne@example.com", payment_method=method
                    )
                )
        # Handgemaakt: voorcontrole met bitcoin, order met iDEAL. Geen korting, wel een order.
        order = self._bestel(self._prepare(), method="mollie")
        self.assertEqual(order.total, Decimal("37.40"))
        self.assertFalse(PromoRedemption.objects.filter(order=order).exists())
        self.assertEqual(sum(line.promo_discount for line in order.lines.all()), 0)
        rate.assert_not_called()

    @patch(RATE, return_value=Decimal("89123.45"))
    def test_sats_without_bitcoin_above_and_below_threshold(self, rate: MagicMock) -> None:
        for drempel in ("0", "50"):
            with self.subTest(drempel=drempel):
                PromoCode.objects.filter(tenant=self.tenant).delete()
                self._code(
                    PromoCode.KIND_SATS, discount_sats=2100, min_amount_incl=Decimal(drempel)
                )
                order = self._bestel(self._prepare(), method="mollie")
                self.assertEqual(order.total, Decimal("37.40"))
                self.assertFalse(PromoRedemption.objects.filter(order=order).exists())
        rate.assert_not_called()

    @patch(RATE, return_value=None)
    def test_sats_without_rate_is_refused_without_order(self, _rate: MagicMock) -> None:
        self._code(PromoCode.KIND_SATS, discount_sats=2100)
        with self.assertRaises(PromoError) as ctx:
            self._bestel(self._prepare())
        self.assertEqual(ctx.exception.message, PROMO_RATE_UNAVAILABLE)
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    @patch(RATE, return_value=Decimal("89123.123456785"))
    def test_rate_with_nine_decimals_is_stored_rounded(self, _rate: MagicMock) -> None:
        """Koude blik 17 nov (3): 9+ decimalen gaf een ValidationError die als "al gebruikt" las."""
        self._code(PromoCode.KIND_SATS, discount_sats=2100)
        order = self._bestel(self._prepare())
        redemption = PromoRedemption.objects.get(order=order)
        self.assertEqual(redemption.btc_eur_rate, Decimal("89123.12345679"))
        self.assertEqual(redemption.discount_incl, Decimal("1.87"))

    @patch(RATE, return_value=Decimal("89123.45"))
    def test_validation_error_is_not_reported_as_used(self, _rate: MagicMock) -> None:
        self._code(PromoCode.KIND_SATS, discount_sats=2100)
        prepared = self._prepare()
        fout = ValidationError({"btc_eur_rate": ["Zorg dat er niet meer dan 8 decimalen zijn."]})
        with (
            patch.object(PromoRedemption.objects, "create", side_effect=fout),
            self.assertRaises(ValidationError),
        ):
            self._bestel(prepared)
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    @patch(RATE, return_value=Decimal("89123.45"))
    def test_real_duplicate_still_reports_used(self, _rate: MagicMock) -> None:
        self._code(PromoCode.KIND_SATS, discount_sats=2100)
        self._bestel(self._prepare())
        prepared = self._prepare(email="bert@example.com")
        dubbel = PromoRedemptionInput(
            prepared.tenant_id,
            prepared.promo_id,
            None,
            None,
            prepared.code,
            "anne@example.com",
            kind=prepared.kind,
        )
        with (
            patch("promotions.services.redemption_discount.promo_already_used", return_value=False),
            self.assertRaises(PromoError) as ctx,
        ):
            self._bestel(dubbel)
        self.assertEqual(ctx.exception.message, PROMO_USED)

    def test_rate_at_placing_is_leading(self) -> None:
        self._code(PromoCode.KIND_SATS, discount_sats=2100)
        prepared = self._prepare()
        with patch(RATE, return_value=Decimal("100000")):
            order = self._bestel(prepared)
        redemption = PromoRedemption.objects.get(order=order)
        self.assertEqual(
            (redemption.discount_incl, redemption.btc_eur_rate),
            (Decimal("2.10"), Decimal("100000")),
        )

    def test_below_threshold_order_goes_through_without_discount(self) -> None:
        self._code(PromoCode.KIND_EUR, discount_amount=Decimal("5"), min_amount_incl=Decimal("50"))
        order = self._bestel(self._prepare(method="mollie"), method="mollie")
        self.assertEqual(order.total, Decimal("37.40"))
        self.assertFalse(PromoRedemption.objects.filter(order=order).exists())

    def test_used_twice_and_max_reached(self) -> None:
        self._code(PromoCode.KIND_EUR, discount_amount=Decimal("1"))
        self._bestel(self._prepare(method="mollie"), method="mollie")
        with self.assertRaises(PromoError) as ctx:
            self._prepare(method="mollie")
        self.assertEqual(ctx.exception.message, PROMO_USED)
        PromoCode.objects.filter(tenant=self.tenant).update(max_uses=1)
        with self.assertRaises(PromoError) as ctx:
            self._prepare(method="mollie", email="bert@example.com")
        self.assertEqual(ctx.exception.message, PROMO_MAX_REACHED)

    def test_plus_tag_is_the_same_address(self) -> None:
        """M-03: ``anne+1@`` omzeilt "één keer per e-mailadres" niet; punten tellen wel."""
        self._code(PromoCode.KIND_EUR, discount_amount=Decimal("1"))
        self._bestel(self._prepare(method="mollie", email="anne@example.com"), method="mollie")
        for alias in ("anne+1@example.com", "Anne+actie@Example.com"):
            with self.subTest(alias=alias):
                with self.assertRaises(PromoError) as ctx:
                    self._prepare(method="mollie", email=alias)
                self.assertEqual(ctx.exception.message, PROMO_USED)
        self.assertIsNotNone(self._prepare(method="mollie", email="an.ne@example.com"))
        self.assertIsNotNone(self._prepare(method="mollie", email="anne@example.org"))
        self.assertIsNotNone(self._prepare(method="mollie", email="annemarie@example.com"))

    def test_code_of_another_tenant_is_unknown(self) -> None:
        self._code(PromoCode.KIND_EUR, discount_amount=Decimal("1"))
        prepared = self._prepare(method="mollie")
        foreign = PromoRedemptionInput(
            prepared.tenant_id + 1,
            prepared.promo_id,
            None,
            None,
            prepared.code,
            prepared.email,
            kind=prepared.kind,
        )
        with self.assertRaises(PromoError) as ctx:
            self._bestel(foreign, method="mollie")
        self.assertEqual(ctx.exception.message, PROMO_UNKNOWN)

    def test_cancel_releases_the_code(self) -> None:
        self._code(PromoCode.KIND_EUR, discount_amount=Decimal("1"))
        order = self._bestel(self._prepare(method="mollie"), method="mollie")
        OrderStatusService().transition(order, "cancelled", reason="test")
        self.assertIsNotNone(PromoRedemption.objects.get(order=order).released_at)
        self.assertIsNotNone(self._prepare(method="mollie"))

    def test_refuses_outside_a_transaction(self) -> None:
        self._code(PromoCode.KIND_EUR, discount_amount=Decimal("1"))
        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        with (
            patch.object(transaction, "get_connection") as conn,
            self.assertRaises(RuntimeError),
        ):
            conn.return_value.in_atomic_block = False
            redeem_discount_into_order(self._prepare(method="mollie"), order)
