"""Cadeau in de checkout: atomisch verzilveren (spec 23) en EUR 0 vóór betaalcontrole (24).

Het cadeauproduct is een eigen, verborgen product (``hide_from_webshop``). Zonder
geldige code weigert de checkout het; met code zet de server er exact één stuk
voor EUR 0 bij. Extra's zijn andere producten en blijven betaald.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.db import transaction
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from gifts.models import GiftGrant
from gifts.services.quote import GiftCredential, GiftQuoteError, build_gift_quote
from gifts.services.redemption import prepare_gift_redemption, redeem_gift_into_order
from gifts.tests_services_quote import make_gift_setup
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_line_pricing import price_gift_unit
from orders.services.order_line_writer import create_gift_order_line
from orders.services.webshop_checkout import (
    CheckoutValidationError,
    place_webshop_order,
    resolve_checkout_price_context,
)
from payments.models import Payment
from products.models import PriceCategory, Product, ProductPrice


class GiftCheckoutBase(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.grant = make_gift_setup(self.tenant, self.vat_laag, self.price_category)
        self.gift_product = self.grant.product
        self.extra = Product.objects.create(
            tenant=self.tenant, name="Krentenbol", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.extra, category=self.price_category, price=Decimal("1.00")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )
        self.pickup_date = timezone.localdate() + timedelta(days=3)

    def _create(self, lines: list[OrderLineInput], **kwargs: Any) -> tuple[Order, str]:
        params: dict[str, Any] = {
            "customer": self.customer,
            "lines": lines,
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "tenant": self.tenant,
            "pickup_date": self.pickup_date,
            "pickup_location": self.location,
            "gift": prepare_gift_redemption(self.tenant, GiftCredential(code=self.grant.code)),
        }
        params.update(kwargs)
        return create_order(**params)


class GiftLineHelperTests(GiftCheckoutBase):
    def test_price_gift_unit_is_one_zero_unit_with_real_vat(self) -> None:
        priced = price_gift_unit(self.gift_product, self.price_category)
        self.assertEqual((priced.total_price, priced.total_tax), (Decimal("0"), Decimal("0")))
        self.assertEqual(priced.unit_price_incl, Decimal("0.00"))
        self.assertEqual(priced.tax_rate, self.vat_laag.rate)

    def test_create_gift_order_line_writes_real_product_line(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("0"),
        )
        line = create_gift_order_line(order, self.gift_product, self.price_category)
        self.assertEqual((line.product_id, line.quantity), (self.gift_product.pk, 1))
        self.assertEqual(line.total_price, Decimal("0.00"))

    def test_resolve_checkout_price_context_matches_default_category(self) -> None:
        category, slug, location = resolve_checkout_price_context(
            tenant=self.tenant, account=None, pickup_location_id=self.location.pk
        )
        self.assertEqual((category, slug, location), (self.price_category, "retail", self.location))
        with self.assertRaises(CheckoutValidationError):
            resolve_checkout_price_context(
                tenant=self.other_tenant, account=None, pickup_location_id=self.location.pk
            )


class GiftRedemptionTests(GiftCheckoutBase):
    """Spec 23: recht, gratis regel en order samen, of niets."""

    def test_gift_only_order_binds_grant_line_and_order(self) -> None:
        order, _token = self._create([])
        grant = GiftGrant.objects.get(pk=self.grant.pk)
        self.assertEqual(grant.order_id, order.pk)
        line = OrderLine.objects.get(order=order)
        self.assertEqual(grant.order_line_id, line.pk)
        self.assertEqual((line.product_id, line.quantity), (self.gift_product.pk, 1))
        self.assertEqual(order.total, Decimal("0.00"))
        log = ActivityLog.objects.get(tenant=self.tenant, action="gift_redeemed")
        self.assertNotIn(self.grant.code, str(log.changes))
        self.assertNotIn("sam@example.com", str(log.changes))

    def test_paid_extras_keep_vat_and_match_quote(self) -> None:
        lines = [OrderLineInput(product_id=self.extra.pk, quantity=2)]
        quote = build_gift_quote(
            tenant=self.tenant,
            credential=GiftCredential(code=self.grant.code),
            lines=lines,
            fulfilment_type="pickup",
            price_category=self.price_category,
            account=None,
        )
        order, _token = self._create(lines)
        self.assertEqual(order.total, quote.total)
        self.assertEqual(order.total, Decimal("2.18"))
        quantities = {line.product_id: line.quantity for line in order.lines.all()}
        self.assertEqual(quantities, {self.gift_product.pk: 1, self.extra.pk: 2})

    def test_second_order_with_same_code_rolls_back_completely(self) -> None:
        self._create([])
        orders_before = Order.objects.count()
        with self.assertRaises(GiftQuoteError):
            self._create([OrderLineInput(product_id=self.extra.pk, quantity=1)])
        self.assertEqual(Order.objects.count(), orders_before)
        self.assertEqual(GiftGrant.objects.filter(order__isnull=False).count(), 1)

    def test_failure_after_binding_releases_nothing(self) -> None:
        with (
            patch(
                "orders.services.order_creation_flow.finalize_order_status",
                side_effect=RuntimeError("stop"),
            ),
            self.assertRaises(RuntimeError),
        ):
            self._create([])
        self.assertFalse(Order.objects.exists())
        grant = GiftGrant.objects.get(pk=self.grant.pk)
        self.assertIsNone(grant.order_id)
        self.assertIsNone(grant.order_line_id)

    def test_minimum_amount_waived_only_for_valid_gift(self) -> None:
        PriceCategory.objects.filter(pk=self.price_category.pk).update(
            minimum_order_amount=Decimal("10.00")
        )
        line = [OrderLineInput(product_id=self.extra.pk, quantity=1)]
        with self.assertRaises(ValueError):
            self._create(line, gift=None)
        order, _token = self._create(line)
        self.assertEqual(order.total, Decimal("1.09"))

    def test_gift_product_as_client_line_is_refused_in_service(self) -> None:
        with self.assertRaises(GiftQuoteError):
            self._create([OrderLineInput(product_id=self.gift_product.pk, quantity=1)])
        self.assertFalse(Order.objects.exists())

    def test_redeem_requires_transaction_and_same_tenant(self) -> None:
        redemption = prepare_gift_redemption(self.tenant, GiftCredential(code=self.grant.code))
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("0"),
        )
        outside = MagicMock(in_atomic_block=False)
        with patch("gifts.services.redemption.transaction.get_connection", return_value=outside):
            with self.assertRaises(RuntimeError):
                redeem_gift_into_order(redemption, order, self.price_category)
        foreign = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="pending",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("0"),
        )
        with transaction.atomic(), self.assertRaises(GiftQuoteError):
            redeem_gift_into_order(redemption, foreign, self.other_price_category)

    def test_expired_between_quote_and_order_fails(self) -> None:
        redemption = prepare_gift_redemption(self.tenant, GiftCredential(code=self.grant.code))
        with patch("django.utils.timezone.now", return_value=self.grant.expires_at):
            with self.assertRaises(GiftQuoteError):
                self._create([], gift=redemption)
        self.assertFalse(Order.objects.exists())


class GiftZeroCheckoutTests(GiftCheckoutBase):
    """Spec 24: EUR 0 zonder betaalkeuze of provider; saldo via de gewone betaalregels."""

    def setUp(self) -> None:
        super().setUp()
        self.price_category.allowed_payment_methods = ["mollie", "cod", "on_account"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])

    def _data(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "customer_name": "Anne",
            "customer_email": "anne@example.com",
            "customer_phone": "0612345678",
            "lines": [],
            "fulfilment_type": "pickup",
            "payment_method": "",
            "pickup_date": self.pickup_date,
            "pickup_location_id": self.location.pk,
            "gift_code": self.grant.code,
        }
        data.update(overrides)
        return data

    def _place(self, data: dict[str, Any], account: CustomerAccount | None = None) -> Any:
        return place_webshop_order(
            tenant=self.tenant,
            data=data,
            account=account,
            idempotency_key=None,
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
        )

    @patch("orders.services._order_status_email.enqueue_new_order_notification", return_value=True)
    @patch(
        "orders.services._order_confirmation_email.enqueue_order_confirmation", return_value=True
    )
    @patch("orders.services.webshop_checkout.PaymentService")
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_valid_gift_without_provider_or_choice_is_processing_without_payment(
        self, _date: MagicMock, payment: MagicMock, confirm: MagicMock, _baker: MagicMock
    ) -> None:
        result = self._place(self._data())
        order = Order.objects.get(pk=result.order.pk)
        self.assertEqual((order.status, order.total, order.payment_method), ("processing", 0, ""))
        self.assertFalse(Payment.objects.filter(order=order).exists())
        self.assertIsNone(result.checkout_url)
        payment.assert_not_called()
        confirm.assert_called_once()
        self.assertEqual(GiftGrant.objects.get(pk=self.grant.pk).order_id, order.pk)

    @patch("orders.services.webshop_checkout.PaymentService")
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_paid_extras_use_normal_mollie_rules(
        self, _date: MagicMock, payment: MagicMock
    ) -> None:
        extra = [{"product_id": self.extra.pk, "quantity": 1}]
        with self.assertRaises(CheckoutValidationError):
            self._place(self._data(lines=extra))
        with self.assertRaises(CheckoutValidationError):
            self._place(self._data(lines=extra, payment_method="mollie"))
        self.assertFalse(Order.objects.exists())
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        payment.return_value.create_payment.return_value = (MagicMock(), "https://pay.test/x")
        result = self._place(self._data(lines=extra, payment_method="mollie"))
        self.assertEqual(result.checkout_url, "https://pay.test/x")
        self.assertEqual(Order.objects.get(pk=result.order.pk).status, "pending")

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_retail_account_may_pay_extras_on_account(self, _date: MagicMock) -> None:
        user = self.user
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        account = CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        extra = [{"product_id": self.extra.pk, "quantity": 1}]
        result = self._place(
            self._data(
                lines=extra, payment_method="on_account", customer_email=self.customer.email
            ),
            account,
        )
        order = Order.objects.get(pk=result.order.pk)
        self.assertEqual((order.payment_method, order.status), ("on_account", "processing"))
        self.assertEqual(order.customer, self.customer)

    def test_rekeningkeuze_bij_gratis_cadeau_weigert_andere_klant(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        with self.assertRaisesMessage(CheckoutValidationError, "eigen klantaccount"):
            self._place(self._data(payment_method="on_account"), account)
        self.assertFalse(Order.objects.exists())
        self.assertIsNone(GiftGrant.objects.get(pk=self.grant.pk).order_id)

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_invalid_code_creates_no_customer_or_order(self, _date: MagicMock) -> None:
        with self.assertRaises(CheckoutValidationError):
            self._place(self._data(gift_code="2222-3333"))
        self.assertFalse(Order.objects.exists())
        self.assertFalse(Customer.objects.filter(email="anne@example.com").exists())

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_hidden_gift_product_without_code_is_refused(self, _date: MagicMock) -> None:
        data = self._data(
            gift_code="",
            payment_method="cod",
            lines=[{"product_id": self.gift_product.pk, "quantity": 1}],
        )
        with self.assertRaises(CheckoutValidationError):
            self._place(data)
        self.assertFalse(Order.objects.exists())

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_price_change_between_quote_and_order_rolls_back(self, _date: MagicMock) -> None:
        with (
            patch("gifts.services.checkout.build_gift_quote") as quote,
            self.assertRaises(CheckoutValidationError),
        ):
            quote.return_value = MagicMock(
                total=Decimal("1.00"), grant_id=self.grant.pk, product_id=self.gift_product.pk
            )
            self._place(self._data(payment_method="cod"))
        self.assertFalse(Order.objects.exists())
        self.assertIsNone(GiftGrant.objects.get(pk=self.grant.pk).order_id)

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_normal_order_regressions_still_need_payment_choice(self, _date: MagicMock) -> None:
        from api.serializers import OrderCreateSerializer

        payload = {
            "customer_name": "Anne",
            "customer_email": "anne@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.extra.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "pickup_date": self.pickup_date.isoformat(),
            "pickup_location_id": self.location.pk,
        }
        serializer = OrderCreateSerializer(data=payload)
        self.assertFalse(serializer.is_valid())
        self.assertIn("payment_method", serializer.errors)
        serializer = OrderCreateSerializer(data={**payload, "lines": [], "payment_method": "cod"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("lines", serializer.errors)
        gift_payload = {**payload, "lines": [], "gift_code": self.grant.code}
        serializer = OrderCreateSerializer(data=gift_payload)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        serializer = OrderCreateSerializer(data={**gift_payload, "fulfilment_type": "delivery"})
        self.assertFalse(serializer.is_valid())
