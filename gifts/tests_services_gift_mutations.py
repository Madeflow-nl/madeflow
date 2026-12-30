"""Spec 27 (volledig): wijzigen, toevoegen of splitsen levert nooit een extra cadeau.

Aanvulling op ``gifts.tests_services_order_policy`` (de wijzigblokkade op de
cadeauorder zelf). Hier: het cadeauproduct als los product op elk wijzigpad
(klant-API, wijzigingsbetaling, backoffice toevoegen, kassa-upsell), het
herprijzen van betaalde regels naast de cadeauregel, en splitsen via HTTP.
"""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.urls import reverse
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from gifts.models import GiftGrant
from gifts.services.order_policy import (
    GIFT_ORDER_LOCKED,
    GIFT_PRODUCT_UNPRICED,
    ensure_customer_lines_allowed,
    ensure_no_extra_gift_product,
    ensure_unpriced_product_is_no_gift,
    gift_product_ids,
)
from gifts.services.quote import GIFT_NO_EXTRA
from gifts.tests_services_order_policy import GiftOrderPolicyBase
from kassa.services.upsell import add_upsell_lines
from orders.api.order_edit_serializers import OrderLineUpdateSerializer
from orders.models import Order, OrderLine
from orders.services.order_edit import OrderEditNotAllowed, OrderEditService
from orders.services.order_split import OrderSplitService
from payments.services_modification import create_modification_payment
from products.models import ProductPrice


class GiftProductOnPlainOrderBase(GiftOrderPolicyBase):
    """Naast de cadeauorder een gewone order van dezelfde klant met één krentenbol."""

    def setUp(self) -> None:
        super().setUp()
        self.plain = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="on_account",
            order_date=self.order.order_date,
            pickup_date=self.pickup_date,
            pickup_location=self.location,
            total=Decimal("1.09"),
        )
        OrderLine.objects.create(
            order=self.plain,
            product=self.extra,
            quantity=1,
            unit_price=Decimal("1.00"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
            tax_rate=Decimal("0.09"),
        )

    def gift_product_count(self, order: Order) -> int:
        return OrderLine.objects.filter(order=order, product=self.gift_product).count()


class GiftProductPolicyTests(GiftProductOnPlainOrderBase):
    def test_gift_product_ids_are_tenant_scoped(self) -> None:
        self.assertEqual(
            gift_product_ids(self.tenant.pk, [self.gift_product.pk, self.extra.pk, None]),
            {self.gift_product.pk},
        )
        self.assertEqual(gift_product_ids(self.other_tenant.pk, [self.gift_product.pk]), set())
        self.assertEqual(gift_product_ids(self.tenant.pk, []), set())

    def test_customer_cannot_add_gift_product(self) -> None:
        ensure_no_extra_gift_product(self.plain, [(self.extra.pk, 4)])
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_NO_EXTRA):
            ensure_no_extra_gift_product(
                self.plain, [(self.extra.pk, 1), (self.gift_product.pk, 1)]
            )

    def test_existing_paid_gift_product_may_stay_or_drop_not_rise(self) -> None:
        OrderEditService().add_order_line(self.plain, self.gift_product.pk, 1)  # betaald, 3.00
        ensure_no_extra_gift_product(self.plain, [(self.gift_product.pk, 1)])
        ensure_no_extra_gift_product(self.plain, [(self.extra.pk, 1)])
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_NO_EXTRA):
            ensure_no_extra_gift_product(self.plain, [(self.gift_product.pk, 2)])

    def test_combined_customer_check_covers_lock_and_extra(self) -> None:
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_ORDER_LOCKED):
            ensure_customer_lines_allowed(self.order, [])
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_NO_EXTRA):
            ensure_customer_lines_allowed(self.plain, [(self.gift_product.pk, 1)])

    def test_unpriced_gift_product_is_refused_other_products_not(self) -> None:
        ensure_unpriced_product_is_no_gift(self.plain, self.extra.pk)
        with self.assertRaisesMessage(ValueError, GIFT_PRODUCT_UNPRICED):
            ensure_unpriced_product_is_no_gift(self.plain, self.gift_product.pk)


class CustomerGiftProductTests(GiftProductOnPlainOrderBase):
    """Klant-API, klantservice en wijzigingsbetaling: geen cadeauproduct erbij."""

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

    def test_serializer_gives_readable_400(self) -> None:
        serializer = OrderLineUpdateSerializer(
            data={"lines": [{"product_id": self.gift_product.pk, "quantity": 1}]},
            context={"order": self.plain, "tenant": self.tenant},
        )
        self.assertFalse(serializer.is_valid())
        self.assertEqual(str(serializer.errors["lines"][0]), GIFT_NO_EXTRA)

    def test_http_add_gift_product_is_400_and_changes_nothing(self) -> None:
        url = reverse("api:order-edit-update-lines", args=[self.plain.pk])
        payload = {
            "lines": [
                {"product_id": self.extra.pk, "quantity": 1},
                {"product_id": self.gift_product.pk, "quantity": 1},
            ]
        }
        response = self.api.post(url, payload, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("cadeaubroodje", response.content.decode())
        self.assertEqual(self.gift_product_count(self.plain), 0)
        self.assertEqual(Order.objects.get(pk=self.plain.pk).total, Decimal("1.09"))

    def test_http_gift_order_lines_stay_locked(self) -> None:
        url = reverse("api:order-edit-update-lines", args=[self.order.pk])
        payload = {"lines": [{"product_id": self.extra.pk, "quantity": 9}]}
        response = self.api.post(url, payload, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assert_gift_intact()

    def test_service_refuses_without_serializer(self) -> None:
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_NO_EXTRA):
            OrderEditService().update_order_lines_for_customer(
                self.plain, [(self.extra.pk, 1), (self.gift_product.pk, 1)]
            )
        self.assertEqual(self.gift_product_count(self.plain), 0)

    @patch("payments.services.PaymentService")
    def test_modification_payment_refused_before_mollie(self, payment_service: MagicMock) -> None:
        with self.assertRaisesMessage(OrderEditNotAllowed, GIFT_NO_EXTRA):
            create_modification_payment(self.plain, [(self.extra.pk, 1), (self.gift_product.pk, 3)])
        payment_service.assert_not_called()
        plain = Order.objects.get(pk=self.plain.pk)
        self.assertIsNone(plain.pending_payment_id)
        self.assertEqual(self.gift_product_count(plain), 0)

    def test_ordinary_customer_edit_still_works(self) -> None:
        OrderEditService().update_order_lines_for_customer(self.plain, [(self.extra.pk, 3)])
        self.assertEqual(Order.objects.get(pk=self.plain.pk).total, Decimal("3.27"))


class StaffGiftProductTests(GiftProductOnPlainOrderBase):
    """Backoffice toevoegen en kassa-upsell: nooit stil een gratis cadeaubroodje."""

    def setUp(self) -> None:
        super().setUp()
        ProductPrice.objects.filter(product=self.gift_product).delete()  # zoals op prod: geen prijs

    def test_add_order_line_refuses_unpriced_gift_product(self) -> None:
        for order in (self.plain, self.order):
            with self.subTest(order=order.pk):
                with self.assertRaisesMessage(ValueError, GIFT_PRODUCT_UNPRICED):
                    OrderEditService().add_order_line(order, self.gift_product.pk, 1)
        self.assertEqual(self.gift_product_count(self.plain), 0)
        self.assertEqual(self.gift_product_count(self.order), 1)
        self.assert_gift_intact()

    def test_backoffice_http_add_gives_clean_400(self) -> None:
        url = reverse("orders:api_add_line", args=[self.order.pk])
        payload = {"product_id": self.gift_product.pk, "quantity": 1}
        response = self.client.post(url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(response.json()["error"], GIFT_PRODUCT_UNPRICED)
        self.assert_gift_intact()

    def test_kassa_upsell_refuses_and_rolls_back(self) -> None:
        lines = [
            {"product_id": self.extra.pk, "quantity": 1},
            {"product_id": self.gift_product.pk, "quantity": 1},
        ]
        with self.assertRaisesMessage(ValueError, GIFT_PRODUCT_UNPRICED):
            add_upsell_lines(
                tenant=self.tenant, order_id=self.order.pk, lines=lines, idempotency_key=uuid4()
            )
        self.assertEqual(self.gift_product_count(self.order), 1)
        self.assertEqual(self.order.lines.get(pk=self.extra_line.pk).quantity, 2)
        self.assert_gift_intact()

    def test_priced_gift_product_may_be_sold_by_bakery(self) -> None:
        ProductPrice.objects.create(
            product=self.gift_product, category=self.price_category, price=Decimal("3.00")
        )
        OrderEditService().add_order_line(self.order, self.gift_product.pk, 1)
        paid = self.order.lines.filter(product=self.gift_product, gift_grant__isnull=True).get()
        self.assertEqual(paid.total_price, Decimal("3.00"))
        self.assert_gift_intact()

    def test_unpriced_ordinary_product_keeps_existing_behaviour(self) -> None:
        ProductPrice.objects.filter(product=self.extra).delete()
        result = OrderEditService().add_order_line(self.plain, self.extra.pk, 1)
        self.assertTrue(result["success"])


class RepricingAndSplitTests(GiftOrderPolicyBase):
    """Betaalde regels herprijzen naast de cadeauregel; splitsen blijft dicht."""

    def test_backoffice_reprice_counts_only_paid_lines(self) -> None:
        updates = [
            {"line_id": self.gift_line.pk, "quantity": 1, "price": Decimal("0.00")},
            {"line_id": self.extra_line.pk, "quantity": 4, "price": Decimal("1.50")},
        ]
        OrderEditService().update_order_lines(self.order, updates)
        order = Order.objects.get(pk=self.order.pk)
        self.assertEqual(order.total, Decimal("6.00"))
        self.assert_gift_intact()

    def test_http_split_execute_is_clean_400_and_changes_nothing(self) -> None:
        url = reverse("orders:api_split_execute", args=[self.order.pk])
        day = "2099-01-05"  # de serializer toetst tegen de echte klok; ver vooruit
        payload = {
            "child_count": 2,
            "allocations": {str(self.extra_line.pk): {"1": 1, "2": 1}},
            "child_pickup_dates": {"1": day, "2": day},
        }
        response = self.client.post(url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("cadeau", response.content.decode())
        self.assertFalse(Order.objects.filter(split_parent=self.order).exists())
        self.assert_gift_intact()

    def test_split_service_refuses_directly(self) -> None:
        result = OrderSplitService().execute_split(
            self.order,
            2,
            {self.extra_line.pk: {"1": 1, "2": 1}},
            {"1": "2099-01-05", "2": "2099-01-05"},
        )
        self.assertFalse(result["split_ok"])
        self.assertEqual(GiftGrant.objects.get(pk=self.grant.pk).order_id, self.order.pk)
