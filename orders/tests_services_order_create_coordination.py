"""Coördinatie bewaart postinvoer en voert nazorg ook zonder tijdsblok correct uit."""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import PickupLocation
from orders.services.order_create import (
    OrderLineInput,
    _prepare_post_shipping,
    _run_order_aftercare,
)
from orders.services.verzenddag import PostPlan
from products.models import Product


class OrderCreateCoordinationTests(FrozenTimeMixin, TwoTenantTestCase):
    def test_non_post_preserves_original_date_and_address_without_normalizing(self) -> None:
        address = {"shipping_address_1": "Nog niet te splitsen"}
        with self.assertNumQueries(0):
            day, result = _prepare_post_shipping(None, [], timezone.localdate(), address)
        self.assertEqual(day, timezone.localdate())
        self.assertIs(result, address)

    def test_post_rejects_sorted_fresh_products_before_address_validation(self) -> None:
        plan = PostPlan(timezone.localdate() + timedelta(days=1), "post_pakket")
        products = [Product(name=name, niet_per_post=True) for name in ("Zuurdesem", "Bol")]
        with self.assertNumQueries(0), self.assertRaisesMessage(ValueError, "Bol, Zuurdesem"):
            _prepare_post_shipping(plan, products, None, {"shipping_address_1": "Onvolledig"})
        day, address = _prepare_post_shipping(
            plan, [], None, {"shipping_address_1": "Dorpsstraat 12a"}
        )
        self.assertEqual(day, plan.verzenddag)
        self.assertIsNotNone(address)
        assert address is not None
        self.assertEqual(address["shipping_house_number"], "12")

    def test_without_slot_only_original_product_dough_is_released(self) -> None:
        lines = [OrderLineInput(product_id=123, quantity=2), OrderLineInput(free_amount=Decimal(1))]
        with (
            patch("orders.services.order_create.release_hold") as slot,
            patch("orders.services.order_create.release_cart_dough") as dough,
            patch("orders.services.order_create.notify_if_day_full") as notify,
            self.assertNumQueries(0),
        ):
            _run_order_aftercare(
                tenant=self.tenant,
                session_key="session",
                dough_holder="holder",
                lines=lines,
                fulfilment_date=timezone.localdate(),
                slot=(None, None, None),
            )
        slot.assert_not_called()
        notify.assert_not_called()
        dough.assert_called_once_with(self.tenant, timezone.localdate(), "holder", [(123, 2)])

    def test_day_notification_needs_no_session_and_dough_needs_a_date(self) -> None:
        location = PickupLocation(tenant=self.tenant, name="Winkel")
        with (
            patch("orders.services.order_create.release_hold") as slot,
            patch("orders.services.order_create.release_cart_dough") as dough,
            patch("orders.services.order_create.notify_if_day_full") as notify,
            self.assertNumQueries(0),
        ):
            _run_order_aftercare(
                tenant=self.tenant,
                session_key=None,
                dough_holder="holder",
                lines=[],
                fulfilment_date=None,
                slot=(location, timezone.localdate(), time(9)),
            )
        slot.assert_not_called()
        dough.assert_not_called()
        notify.assert_called_once_with(self.tenant, location, timezone.localdate())
