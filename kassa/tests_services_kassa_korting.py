"""Handmatige korting aan de kassa: euro of procent, verdeeld en bevroren, één per order."""

from __future__ import annotations

from decimal import Decimal

from django.db import transaction

from core.models import ActivityLog
from kassa.services.kassa_korting import (
    KORTING_AL_GEGEVEN,
    KORTING_NIET_NUL,
    KORTING_PCT_MAX,
    KassaKorting,
    KortingError,
    apply_handmatige_korting,
    check_handmatige_korting,
    handmatig_bedrag,
    order_heeft_korting,
)
from orders.models import ManualDiscount, Order
from orders.services.order_create import OrderLineInput, create_order
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice
from promotions.models import PromoCode
from promotions.services.redemption import prepare_promo_redemption
from promotions.tests_services_redemption_discount import DiscountOpzet


class KassaKortingOpzet(DiscountOpzet):
    """Het mandje uit de mockup: 2x 5,50 + 6,50 + 4,25 = 21,75."""

    def _artikel(self, naam: str, incl: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=incl_to_excl(Decimal(incl), self.vat_laag.rate),
        )
        return product

    def _mandje(self, **kwargs: object) -> Order:
        zondag = self._artikel("Zondagsbrood", "5.50")
        speculaas = self._artikel("Gevulde speculaas", "6.50")
        rochers = self._artikel("Rochers", "4.25")
        order, _token = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(product_id=zondag.pk, quantity=2),
                OrderLineInput(product_id=speculaas.pk, quantity=1),
                OrderLineInput(product_id=rochers.pk, quantity=1),
            ],
            fulfilment_type="counter",
            payment_method="cash",
            tenant=self.tenant,
            **kwargs,  # type: ignore[arg-type]
        )
        self.assertEqual(order.total, Decimal("21.75"))
        return order

    def _geef(self, order: Order, soort: str, waarde: str) -> Decimal:
        with transaction.atomic():
            return apply_handmatige_korting(
                order, KassaKorting(soort, Decimal(waarde)), user=self.user
            )


class HandmatigeKortingTests(KassaKortingOpzet):
    def test_euro_discount_is_spread_and_frozen(self) -> None:
        order = self._mandje()
        self.assertEqual(self._geef(order, "eur", "5.00"), Decimal("5.00"))
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("16.75"))
        self.assertEqual(sum(line.promo_discount for line in order.lines.all()), Decimal("5.00"))
        korting = ManualDiscount.objects.get(order=order)
        self.assertEqual(
            (korting.kind, korting.value, korting.amount_incl, korting.given_by),
            ("eur", Decimal("5.00"), Decimal("5.00"), self.user),
        )
        log = ActivityLog.objects.get(tenant=self.tenant, action="manual_discount")
        self.assertEqual(log.changes["amount_incl"], "5.00")
        self.assertEqual(log.target_id, order.pk)

    def test_percentage_matches_the_mockup(self) -> None:
        order = self._mandje()
        self.assertEqual(self._geef(order, "pct", "10"), Decimal("2.18"))
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("19.57"))

    def test_euro_above_the_basket_is_capped(self) -> None:
        order = self._mandje()
        self.assertEqual(self._geef(order, "eur", "50.00"), Decimal("21.75"))
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual(ManualDiscount.objects.get(order=order).value, Decimal("50.00"))

    def test_invalid_values_are_refused(self) -> None:
        order = self._mandje()
        for soort, waarde, melding in (
            ("pct", "0", KORTING_NIET_NUL),
            ("pct", "-5", KORTING_NIET_NUL),
            ("eur", "0", KORTING_NIET_NUL),
            ("pct", "100.01", KORTING_PCT_MAX),
        ):
            with self.subTest(soort=soort, waarde=waarde):
                with self.assertRaisesMessage(KortingError, melding):
                    self._geef(order, soort, waarde)
        with self.assertRaisesMessage(KortingError, KORTING_NIET_NUL):
            handmatig_bedrag(KassaKorting("eur", None), Decimal("10"))
        self.assertFalse(ManualDiscount.objects.exists())
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("21.75"))

    def test_hundred_percent_is_allowed(self) -> None:
        order = self._mandje()
        self.assertEqual(self._geef(order, "pct", "100"), Decimal("21.75"))

    def test_second_discount_is_refused(self) -> None:
        order = self._mandje()
        self._geef(order, "pct", "10")
        with self.assertRaisesMessage(KortingError, KORTING_AL_GEGEVEN):
            self._geef(order, "eur", "1.00")
        self.assertEqual(ManualDiscount.objects.count(), 1)

    def test_order_with_a_promo_code_gets_no_manual_discount(self) -> None:
        self._code(PromoCode.KIND_EUR, "KASSATEST", discount_amount=Decimal("2.00"))
        promo = prepare_promo_redemption(
            self.tenant, "KASSATEST", "", payment_method="cash", email_optional=True
        )
        order = self._mandje_met_code(promo)
        with self.assertRaisesMessage(KortingError, KORTING_AL_GEGEVEN):
            self._geef(order, "eur", "1.00")

    def _mandje_met_code(self, promo: object) -> Order:
        brood = self._artikel("Desem", "10.00")
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=brood.pk, quantity=1)],
            fulfilment_type="counter",
            payment_method="cash",
            tenant=self.tenant,
            promo=promo,  # type: ignore[arg-type]
        )
        self.assertEqual(order.total, Decimal("8.00"))
        return order

    def test_check_refuses_a_code_as_manual_discount(self) -> None:
        with self.assertRaises(ValueError):
            check_handmatige_korting(KassaKorting("code", code="KASSATEST"))
        check_handmatige_korting(KassaKorting("pct", Decimal("5")))

    def test_order_heeft_korting_follows_the_lines(self) -> None:
        order = self._mandje()
        self.assertFalse(order_heeft_korting(order))
        self._geef(order, "eur", "1.00")
        self.assertTrue(order_heeft_korting(order))
