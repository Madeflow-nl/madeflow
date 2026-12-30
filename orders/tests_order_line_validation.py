"""Ongeldige orderregeltypen worden aan de buitendeur geweigerd."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any, cast
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from core.models import Tenant
from orders.forms import OrderCreateForm
from orders.services.free_line import resolve_free_line
from orders.services.order_create import OrderLineInput
from orders.services.order_create_prepare import _validate_lines
from orders.views.order_create import _handle_post, _parse_lines


def form_data(lines: Any) -> dict[str, str]:
    return {
        "customer_type": "existing",
        "fulfilment_type": "counter",
        "payment_method": "cod",
        "order_lines_json": json.dumps(lines),
    }


class OrderLineValidationTests(SimpleTestCase):
    def test_invalid_shapes_are_field_errors(self) -> None:
        line: Any
        for line in (
            None,
            [],
            1,
            "regel",
            True,
            {"product_id": [], "quantity": 1},
            {"product_id": True, "quantity": 1},
            {"product_id": 1.5, "quantity": 1},
            {"product_id": 1, "quantity": "2"},
            {"product_id": 1, "quantity": True},
            {"product_id": 1, "quantity": 1.5},
            {"product_id": 1, "quantity": 0},
            {"product_id": 1, "quantity": 1000},
            {"product_id": 1, "quantity": 1, "custom_text": []},
            {"product_id": 1, "quantity": 1, "selected_option_ids": "12"},
            {"product_id": 1, "quantity": 1, "selected_option_ids": [True]},
            {"free_amount": "NaN"},
            {"free_amount": "Infinity"},
            {"free_amount": []},
            {"free_amount": True},
            {"free_amount": "1.50", "quantity": None},
            {"free_amount": "1.50", "preset_id": []},
            {"free_amount": "1.50", "description": {}},
        ):
            with self.subTest(line=line):
                form = OrderCreateForm(form_data([line]))
                self.assertFalse(form.is_valid())
                self.assertIn("order_lines_json", form.errors)

    def test_valid_inputs_still_parse_without_loss(self) -> None:
        lines = [
            {"product_id": "12", "quantity": 2, "selected_option_ids": [3], "custom_text": "Hoi"},
            {"free_amount": "2.50", "preset_id": "7"},
        ]
        form = OrderCreateForm(form_data(lines))
        self.assertTrue(form.is_valid(), form.errors)
        parsed = _parse_lines(form.cleaned_data["order_lines_json"])
        self.assertEqual((parsed[0].product_id, parsed[0].quantity), (12, 2))
        self.assertEqual(parsed[0].selected_option_ids, [3])
        self.assertEqual(parsed[1].free_amount, Decimal("2.50"))
        self.assertEqual(parsed[1].quantity, 1)

    def test_invalid_post_stops_before_customer_and_shows_error(self) -> None:
        request = RequestFactory().post("/", form_data([None]))
        cast(Any, request).tenant = None
        with (
            patch("orders.views.order_create.get_or_create_counter_customer") as customer,
            patch("orders.views.order_create._build_error_context", return_value={}),
            patch("orders.views.order_create.render") as render,
            patch("orders.views.order_create.messages.error") as error,
        ):
            _handle_post(request)
        customer.assert_not_called()
        render.assert_called_once()
        error.assert_called()


class OrderLineServiceValidationTests(SimpleTestCase):
    def test_service_rejects_invalid_quantities(self) -> None:
        for quantity in (0, -1, True, 1.5, "2", 1000):
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                _validate_lines([OrderLineInput(product_id=1, quantity=cast(Any, quantity))])

    def test_free_line_rejects_nonfinite_amount_before_lookup(self) -> None:
        for value in ("NaN", "sNaN", "Infinity", "-Infinity"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_free_line(tenant=Tenant(), free_amount=Decimal(value), incl_vat=True)

    def test_direct_free_line_service_rejects_noninteger_quantity(self) -> None:
        for quantity in (True, 1.5, "2"):
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                resolve_free_line(
                    tenant=Tenant(),
                    free_amount=Decimal("2.50"),
                    incl_vat=True,
                    quantity=cast(Any, quantity),
                )

    def test_service_accepts_quantity_boundaries(self) -> None:
        for quantity in (1, 999):
            _validate_lines([OrderLineInput(product_id=1, quantity=quantity)])
