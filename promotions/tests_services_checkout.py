"""Checkout-regels voor een actiecode: dezelfde meerveldregel aan de buitendeur en als vangnet."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.services.webshop_checkout import CheckoutValidationError
from products.models import Product
from promotions.models import PromoCode
from promotions.services.checkout import (
    PROMO_NO_RECURRING,
    prepare_webshop_promo,
    promo_input_errors,
)
from promotions.services.quote import PROMO_UNKNOWN
from promotions.services.redemption import PROMO_NOT_WITH_GIFT


class PromoCheckoutServiceTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        reward = Product.objects.create(
            tenant=self.tenant, name="Tarwebloem", is_active=True, vat_category=self.vat_laag
        )
        self.promo = PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=reward,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=60),
            is_active=True,
        )

    def test_input_errors(self) -> None:
        self.assertEqual(promo_input_errors("", has_gift=True, recurring=True), {})
        self.assertEqual(
            promo_input_errors("CODE5", has_gift=False, recurring=True),
            {"promo_code": PROMO_NO_RECURRING},
        )
        self.assertEqual(
            promo_input_errors("CODE5", has_gift=True, recurring=False),
            {"promo_code": PROMO_NOT_WITH_GIFT},
        )
        self.assertEqual(
            promo_input_errors("!!", has_gift=False, recurring=False),
            {"promo_code": PROMO_UNKNOWN},
        )

    def test_prepare_webshop_promo_is_the_safety_net(self) -> None:
        data = {
            "promo_code": "graanbroeders5",
            "customer_email": "a@example.com",
            "lines": [{"product_id": 1, "quantity": 1}],
        }
        prepared = prepare_webshop_promo(self.tenant, data, has_gift=False)
        assert prepared is not None
        self.assertEqual(prepared.promo_id, self.promo.pk)
        self.assertIsNone(prepare_webshop_promo(self.tenant, {}, has_gift=False))
        with self.assertRaises(CheckoutValidationError):
            prepare_webshop_promo(self.tenant, data, has_gift=True)
        with self.assertRaises(CheckoutValidationError):
            prepare_webshop_promo(self.tenant, {**data, "promo_code": "ONBEKEND"}, has_gift=False)


class PromoOnlyServiceTests(PromoCheckoutServiceTests):
    """Vangnet achter de serializer en in create_order (ADR-0002 regel 2)."""

    def test_promo_only_rules(self) -> None:
        from promotions.services.checkout import (
            free_promo_only_data,
            is_free_promo_only,
            is_promo_only,
            promo_rule_errors,
        )
        from promotions.services.redemption import PROMO_ONLY_NEEDS_PRODUCT

        data = {"lines": [], "promo_code": "graanbroeders5", "fulfilment_type": "pickup"}
        self.assertTrue(is_promo_only(data) and is_free_promo_only(data))
        self.assertFalse(is_free_promo_only({**data, "fulfilment_type": "delivery"}))
        self.assertFalse(is_promo_only({**data, "promo_code": ""}))
        self.assertEqual(promo_rule_errors(self.tenant, data), {"lines": PROMO_ONLY_NEEDS_PRODUCT})
        self.assertEqual(
            promo_rule_errors(self.tenant, {**data, "promo_code": "ONBEKEND1"}),
            {"promo_code": PROMO_UNKNOWN},
        )
        self.assertEqual(promo_rule_errors(self.tenant, {**data, "lines": [{"x": 1}]}), {})
        self.assertFalse(is_promo_only({**data, "fulfilment_type": "digital"}))
        self.assertEqual(
            promo_rule_errors(self.tenant, {**data, "fulfilment_type": "digital"}),
            {"lines": PROMO_ONLY_NEEDS_PRODUCT},
        )
        free, cleaned = free_promo_only_data({**data, "payment_method": "mollie"})
        self.assertEqual((free, cleaned["payment_method"]), (True, ""))
        self.assertEqual(free_promo_only_data({**data, "lines": [{"x": 1}]})[0], False)
        PromoCode.objects.filter(pk=self.promo.pk).update(min_amount_incl=Decimal("0"))
        self.assertEqual(promo_rule_errors(self.tenant, data), {})

    def test_safety_net_refuses_threshold_code_without_products(self) -> None:
        data = {"lines": [], "promo_code": "GRAANBROEDERS5", "customer_email": "a@b.nl"}
        with self.assertRaises(CheckoutValidationError):
            prepare_webshop_promo(self.tenant, data, has_gift=False)

    def test_settle_refuses_a_total_above_zero(self) -> None:
        from orders.models import Order
        from promotions.services.checkout import PROMO_ONLY_NOT_FREE, settle_free_promo_only

        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=5
        )
        settle_free_promo_only(order, False)  # geen alleen-cadeau: niets
        with self.assertRaisesMessage(CheckoutValidationError, PROMO_ONLY_NOT_FREE):
            settle_free_promo_only(order, True)

    def test_create_order_without_lines_and_promo_fails_closed(self) -> None:
        from orders.services.order_create import create_order

        with self.assertRaises(ValueError):
            create_order(
                customer=self.customer,
                lines=[],
                fulfilment_type="counter",
                payment_method="cod",
                tenant=self.tenant,
            )
