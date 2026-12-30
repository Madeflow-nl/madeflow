"""Spec 27 (MVP): een cadeauorder kan het gratis broodje niet kopiëren of ophogen.

Dekt elk wijzigpad: klant-API en wijzigingsbetaling (weigeren), backoffice-
regelbewerking en kassa-afhaalbewerking (cadeauregel blijft staan, nette 400/409
in plaats van een PROTECT-fout), toevoegen (geen samenvoeging met de cadeauregel),
vaste bestelling van een cadeauorder (weigeren). Datum verzetten en annuleren
blijven gewoon werken.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.urls import reverse

from accounts.models import CustomerAccount
from gifts.models import GiftGrant
from gifts.services.order_policy import (
    GIFT_LINE_LOCKED,
    GIFT_NO_SCHEDULE,
    GIFT_ORDER_LOCKED,
    ensure_customer_lines_editable,
    ensure_gift_lines_kept,
    ensure_order_not_gift_template,
    gift_line_ids,
    order_has_gift,
)
from kassa.services.afhaal_edit import update_pickup_order_lines
from orders.api.order_edit_serializers import OrderLineUpdateSerializer
from orders.models import Order, OrderLine
from orders.services.order_create import OrderLineInput
from orders.services.order_edit import OrderEditNotAllowed, OrderEditService, update_pickup_date
from orders.services.order_status import OrderStatusService
from orders.tests_services_gift_checkout import GiftCheckoutBase
from payments.services_modification import create_modification_payment
from recurring_orders.services.create import ScheduleValidationError, create_schedule

KEY = "33333333-3333-4333-8333-333333333333"


class GiftOrderPolicyBase(GiftCheckoutBase):
    def setUp(self) -> None:
        super().setUp()
        self.order, _token = self._create(
            [OrderLineInput(product_id=self.extra.pk, quantity=2)], idempotency_key=KEY
        )
        self.gift_line = OrderLine.objects.get(gift_grant__pk=self.grant.pk)
        self.extra_line = self.order.lines.get(product=self.extra)

    def _updates(self, gift_qty: int = 1, gift_price: str = "0.00") -> list[dict[str, object]]:
        return [
            {"line_id": self.gift_line.pk, "quantity": gift_qty, "price": Decimal(gift_price)},
            {"line_id": self.extra_line.pk, "quantity": 3, "price": Decimal("1.00")},
        ]

    def assert_gift_intact(self) -> None:
        line = OrderLine.objects.get(pk=self.gift_line.pk)
        self.assertEqual((line.quantity, line.total_price), (1, Decimal("0.00")))
        self.assertEqual(GiftGrant.objects.get(pk=self.grant.pk).order_line_id, line.pk)


class OrderPolicyServiceTests(GiftOrderPolicyBase):
    def test_detects_gift_order_and_line(self) -> None:
        self.assertTrue(order_has_gift(self.order))
        self.assertEqual(gift_line_ids(self.order), {self.gift_line.pk})
        plain = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=self.order.order_date,
            total=Decimal("1.00"),
        )
        self.assertFalse(order_has_gift(plain))
        self.assertEqual(gift_line_ids(plain), set())
        ensure_customer_lines_editable(plain)
        ensure_order_not_gift_template(plain)

    def test_customer_lines_are_locked(self) -> None:
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_ORDER_LOCKED):
            ensure_customer_lines_editable(self.order)

    def test_gift_line_must_stay_one_for_zero(self) -> None:
        ensure_gift_lines_kept(self.order, self._updates())
        for updates in (
            self._updates(gift_qty=2),
            self._updates(gift_price="3.50"),
            self._updates()[1:],
            [{"line_id": self.gift_line.pk, "quantity": "x", "price": "nee"}],
        ):
            with self.subTest(updates=updates):
                with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_LINE_LOCKED):
                    ensure_gift_lines_kept(self.order, updates)

    def test_gift_order_is_no_schedule_template(self) -> None:
        with self.assertRaisesMessage(ValueError, GIFT_NO_SCHEDULE):
            ensure_order_not_gift_template(self.order)


class BackofficeLineEditTests(GiftOrderPolicyBase):
    """Balie en backoffice: betaalde regels bewerken mag, de cadeauregel niet."""

    def test_paid_lines_editable_gift_line_kept(self) -> None:
        OrderEditService().update_order_lines(self.order, self._updates())
        self.assert_gift_intact()
        self.assertEqual(OrderLine.objects.get(pk=self.extra_line.pk).quantity, 3)

    def test_raise_or_remove_gift_line_refused_without_change(self) -> None:
        total = Order.objects.get(pk=self.order.pk).total
        for updates in (self._updates(gift_qty=2), self._updates()[1:]):
            with self.subTest(updates=updates):
                with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_LINE_LOCKED):
                    OrderEditService().update_order_lines(self.order, updates)
        self.assert_gift_intact()
        self.assertEqual(Order.objects.get(pk=self.order.pk).total, total)

    def test_backoffice_api_gives_clean_400_not_protect_500(self) -> None:
        url = reverse("orders:api_update_lines", args=[self.order.pk])
        payload = {"updates": [{"line_id": self.extra_line.pk, "quantity": 3, "price": 1.0}]}
        response = self.client.post(url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["error"], GIFT_LINE_LOCKED)
        self.assert_gift_intact()

    def test_add_same_product_at_zero_never_merges_into_gift_line(self) -> None:
        OrderEditService().add_order_line(
            self.order, self.gift_product.pk, 1, price_override=Decimal("0.00")
        )
        self.assert_gift_intact()
        self.assertEqual(self.order.lines.filter(product=self.gift_product).count(), 2)

    def test_kassa_pickup_edit_refuses_gift_line_change(self) -> None:
        lines = [
            {"line_id": self.gift_line.pk, "quantity": 2},
            {"line_id": self.extra_line.pk, "quantity": 2},
        ]
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_LINE_LOCKED):
            update_pickup_order_lines(tenant=self.tenant, order_id=self.order.pk, lines=lines)
        self.assert_gift_intact()


class CustomerLineEditTests(GiftOrderPolicyBase):
    """Klant: geen regelwijziging, geen wijzigingsbetaling; datum en annuleren wel."""

    def test_serializer_gives_readable_refusal(self) -> None:
        serializer = OrderLineUpdateSerializer(
            data={"lines": [{"product_id": self.extra.pk, "quantity": 5}]},
            context={"order": self.order, "tenant": self.tenant},
        )
        self.assertFalse(serializer.is_valid())
        self.assertEqual(str(serializer.errors["non_field_errors"][0]), GIFT_ORDER_LOCKED)

    def test_service_refuses_customer_lines(self) -> None:
        new_lines = [(self.gift_product.pk, 1), (self.extra.pk, 5)]
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_ORDER_LOCKED):
            OrderEditService().update_order_lines_for_customer(self.order, new_lines)
        self.assert_gift_intact()

    @patch("payments.services.PaymentService")
    def test_modification_payment_refused_before_mollie(self, payment_service: MagicMock) -> None:
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_ORDER_LOCKED):
            create_modification_payment(self.order, [(self.extra.pk, 9)])
        payment_service.assert_not_called()
        self.assertIsNone(Order.objects.get(pk=self.order.pk).pending_payment_id)

    def test_pickup_date_move_and_cancel_still_work(self) -> None:
        new_date = self.pickup_date + timedelta(days=1)
        update_pickup_date(self.order, new_date, self.tenant, send_customer_mail=False)
        self.assertEqual(Order.objects.get(pk=self.order.pk).pickup_date, new_date)
        OrderStatusService().transition(self.order, "cancelled", notify_customer=False)
        self.assertEqual(Order.objects.get(pk=self.order.pk).status, "cancelled")
        self.assert_gift_intact()

    def test_no_schedule_from_gift_order(self) -> None:
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        with self.assertRaisesMessage(ScheduleValidationError, GIFT_NO_SCHEDULE):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.order,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=self.pickup_date + timedelta(days=7),
                created_by_tenant=True,
            )


@override_settings(ROOT_URLCONF="shop.urls")
class ShopEditPageTests(GiftOrderPolicyBase):
    def test_edit_page_shows_fixed_products_without_editor(self) -> None:
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("shop-order-edit", args=[self.order.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["gift_locked"])
        self.assertFalse(response.context["can_start_recurring"])
        body = response.content.decode()
        self.assertIn("Daarom kun je de producten niet online", body)
        self.assertNotIn("Bevestig wijzigingen", body)
