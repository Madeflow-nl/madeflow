"""Alleen de bewezen duplicate mag via de bestaande, beveiligde replay herstellen."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError
from django.test import RequestFactory
from django.utils import timezone

from api.views.webshop_order import _replay_after_duplicate
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order
from orders.services.webshop_checkout import CheckoutValidationError


class CheckoutDuplicateReplayTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.key = str(uuid4())
        self.data: dict[str, Any] = {"idempotency_key": self.key}
        self.request = RequestFactory().post("/api/orders/")
        vars(self.request)["tenant"] = self.tenant
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            status="pending",
            payment_method="not_paid",
            fulfilment_type="pickup",
            total=Decimal("4.00"),
            total_tax=Decimal("0.33"),
            idempotency_key=self.key,
        )

    def _error(
        self, constraint: str | None = "unique_idempotency_key_per_tenant"
    ) -> IntegrityError:
        error = IntegrityError("test collision")
        if constraint is not None:
            cause = Exception("test PostgreSQL diagnostic")
            vars(cause)["diag"] = SimpleNamespace(constraint_name=constraint)
            error.__cause__ = cause
        return error

    def test_duplicate_returns_existing_order_and_token(self) -> None:
        response = _replay_after_duplicate(self._error(), self.request, self.data, None)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["order_id"], self.order.pk)
        self.assertEqual(response.data["tracking_token"], str(self.order.tracking_token))
        self.assertEqual(response.data["total"], "4.00")
        self.assertEqual(Order.objects.count(), 1)

    def test_other_integrity_errors_are_not_hidden_by_an_existing_key(self) -> None:
        for constraint in (None, "unique_order_number_per_tenant"):
            error = self._error(constraint)
            with self.assertNumQueries(0), self.assertRaises(IntegrityError) as caught:
                _replay_after_duplicate(error, self.request, self.data, None)
            self.assertIs(caught.exception, error)

    def test_empty_key_never_matches_a_keyless_order(self) -> None:
        error = self._error()
        with self.assertNumQueries(0), self.assertRaises(IntegrityError) as caught:
            _replay_after_duplicate(error, self.request, {"idempotency_key": None}, None)
        self.assertIs(caught.exception, error)

    def test_no_matching_order_or_foreign_tenant_preserves_original_error(self) -> None:
        error = self._error()
        for tenant, key in ((self.tenant, str(uuid4())), (self.other_tenant, self.key)):
            vars(self.request)["tenant"] = tenant
            with self.assertRaises(IntegrityError) as caught:
                _replay_after_duplicate(error, self.request, {"idempotency_key": key}, None)
            self.assertIs(caught.exception, error)

    def test_different_gift_still_refuses_replay_without_exposing_order(self) -> None:
        with patch("api.views.webshop_order.log_bestelpoging") as log:
            response = _replay_after_duplicate(
                self._error(), self.request, {**self.data, "gift_code": "ANDER-CADEAU"}, None
            )
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("order_id", response.data)
        log.assert_called_once()

    def test_recurring_refusals_keep_status_and_original_context_during_recovery(self) -> None:
        intent = {"frequency": "weekly"}
        data = {**self.data, "recurring_intent": intent}
        for status in (400, 403):
            with (
                patch("api.views.webshop_order.log_bestelpoging") as log,
                patch(
                    "api.views.webshop_order.replay_webshop_order",
                    side_effect=CheckoutValidationError("Herhaalintentie geweigerd", status),
                ) as replay,
            ):
                response = _replay_after_duplicate(self._error(), self.request, data, None)
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.data, {"error": "Herhaalintentie geweigerd"})
            self.assertEqual(replay.call_args.args, (self.tenant, self.key))
            self.assertIs(replay.call_args.kwargs["recurring_intent"], intent)
            log.assert_called_once()
