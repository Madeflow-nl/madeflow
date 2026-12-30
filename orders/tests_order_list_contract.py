"""Gedragscontract van de bestellijst vóór opsplitsing van input en presentatie."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.http import QueryDict
from django.urls import reverse
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.forms_order_list import OrderListParametersForm
from orders.models import Order, PickupLocation
from payments.models import Payment


class OrderListContractTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

    def _order(self, **kwargs: Any) -> Order:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location,
            "fulfilment_type": "pickup",
            "total": Decimal("10.00"),
            "is_seen": False,
        }
        values.update(kwargs)
        return Order.objects.create(**values)

    def _get(self, **params: Any) -> dict[str, Any]:
        response = self.client.get(
            reverse("orders:api_list"), params, HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}"
        )
        self.assertEqual(response.status_code, 200)
        data: dict[str, Any] = response.json()
        return data

    def test_mark_seen_uses_presence_and_only_changes_the_visible_page(self) -> None:
        shown = self._order(total=Decimal("1.00"))
        later = self._order(total=Decimal("2.00"))
        foreign = self._order(
            tenant=self.other_tenant, customer=self.other_customer, pickup_location=None
        )
        for value in ("0", "", "1"):
            with self.subTest(value=value):
                shown.is_seen = False
                shown.save(update_fields=["is_seen"])
                data = self._get(mark_seen=value, limit="1", sort="total", dir="asc")
                self.assertEqual([item["id"] for item in data["items"]], [shown.pk])
                self.assertFalse(data["items"][0]["is_seen"])
                for order in (shown, later, foreign):
                    order.refresh_from_db()
                self.assertTrue(shown.is_seen)
                self.assertFalse(later.is_seen)
                self.assertFalse(foreign.is_seen)
                self.assertEqual(data["total"], 2)
                self.assertEqual(data["counts"]["all"], 2)

    def test_tab_search_and_pagination_do_not_change_the_base_counts(self) -> None:
        matching = self._order(status="pending", notes="Opmerking", billing_company="Zoek")
        self._order(status="pending", billing_company="Anders")
        self._order(notes="Andere opmerking", billing_company="Zoek")
        self._order(
            tenant=self.other_tenant,
            customer=self.other_customer,
            pickup_location=None,
            status="pending",
            notes="Geheim",
        )
        data = self._get(show_all="true", tab="new", search="  Zoek  ", limit="1")
        self.assertEqual([item["id"] for item in data["items"]], [matching.pk])
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["counts"], {"all": 3, "new": 2, "remarks": 2, "cod_ready_overdue": 0})
        empty_page = self._get(show_all="true", tab="new", search="Zoek", offset="1")
        self.assertEqual(empty_page["items"], [])
        self.assertEqual(empty_page["total"], 1)
        self.assertEqual(empty_page["counts"], data["counts"])

    def test_unknown_filter_and_tab_and_blank_search_leave_the_base_result(self) -> None:
        self._order()
        self._order(status="pending")
        baseline = self._get()
        self.assertEqual(self._get(filter="onbekend", tab="onbekend", search="  "), baseline)

    def test_only_literal_true_enables_show_all(self) -> None:
        active = self._order()
        pending = self._order(status="pending")
        for value in ("1", "True", "false", "", "true"):
            with self.subTest(value=value):
                data = self._get(show_all=value)
                expected = {active.pk, pending.pk} if value == "true" else {active.pk}
                self.assertEqual({item["id"] for item in data["items"]}, expected)

    def test_invalid_dates_fall_back_and_empty_primary_date_uses_alias(self) -> None:
        today = timezone.localdate()
        past = self._order(pickup_date=today - timedelta(days=1))
        current = self._order()
        self._order(pickup_date=today + timedelta(days=14))
        cases = (
            ({"from": "ongeldig", "to": "ongeldig"}, {current.pk}),
            ({"from": "ongeldig", "start_date": str(past.pickup_date)}, {current.pk}),
            (
                {"from": "", "start_date": str(past.pickup_date), "to": str(today)},
                {past.pk, current.pk},
            ),
            ({"start_date": str(past.pickup_date), "end_date": str(today)}, {past.pk, current.pk}),
            ({"pickup_date": str(past.pickup_date)}, {past.pk}),
        )
        for params, expected in cases:
            with self.subTest(params=params):
                self.assertEqual({item["id"] for item in self._get(**params)["items"]}, expected)

    def test_period_all_skips_default_window_but_keeps_explicit_dates(self) -> None:
        today = timezone.localdate()
        past = self._order(pickup_date=today - timedelta(days=20))
        current = self._order()
        future = self._order(pickup_date=today + timedelta(days=20))
        self.assertEqual(
            {item["id"] for item in self._get(period="all")["items"]},
            {past.pk, current.pk, future.pk},
        )
        bounded = self._get(period="all", **{"from": str(today), "to": str(today)})
        self.assertEqual([item["id"] for item in bounded["items"]], [current.pk])

    def test_multi_filters_ignore_invalid_values_without_widening_tenant_scope(self) -> None:
        second_location = PickupLocation.objects.create(tenant=self.tenant, name="Markt")
        foreign_location = PickupLocation.objects.create(tenant=self.other_tenant, name="Geheim")
        cancelled = self._order(status="cancelled")
        refunded = self._order(status="refunded", pickup_location=second_location)
        self._order(status="processing")
        self._order(
            tenant=self.other_tenant,
            customer=self.other_customer,
            pickup_location=foreign_location,
            status="cancelled",
        )
        data = self._get(
            status=["cancelled", "refunded", "onbekend"],
            pickup_location=[
                str(self.location.pk),
                "ongeldig",
                str(second_location.pk),
                str(foreign_location.pk),
            ],
        )
        self.assertEqual({item["id"] for item in data["items"]}, {cancelled.pk, refunded.pk})
        self.assertEqual(data["counts"]["all"], 2)

    def test_invalid_sort_uses_date_desc_and_invalid_direction_uses_desc(self) -> None:
        today = timezone.localdate()
        recent = self._order(pickup_date=today, total=Decimal("10.00"))
        future = self._order(pickup_date=today + timedelta(days=1), total=Decimal("20.00"))
        completed = self._order(status="completed", total=Decimal("30.00"))
        for params in ({"sort": "onbekend", "dir": "asc"}, {"sort": "total", "dir": "onbekend"}):
            with self.subTest(params=params):
                self.assertEqual(
                    [item["id"] for item in self._get(**params)["items"]],
                    [future.pk, recent.pk, completed.pk],
                )

    def test_pagination_defaults_cap_and_total_are_independent(self) -> None:
        for amount in range(201):
            self._order(total=Decimal(amount))
        for params in (
            {},
            {"limit": "ongeldig", "offset": "ongeldig"},
            {"limit": "999", "offset": "-1"},
        ):
            with self.subTest(params=params):
                data = self._get(sort="total", dir="asc", **params)
                self.assertEqual(len(data["items"]), 200)
                self.assertEqual(data["total"], 201)
                self.assertEqual(data["items"][0]["total"], "0.00")
        last = self._get(sort="total", dir="asc", offset="200", limit="10")
        self.assertEqual(len(last["items"]), 1)
        self.assertEqual(last["items"][0]["total"], "200.00")

    def test_zero_limit_does_not_mark_an_unseen_order(self) -> None:
        order = self._order()
        data = self._get(limit="0", mark_seen="1")
        self.assertEqual(data["items"], [])
        self.assertEqual(data["total"], 1)
        order.refresh_from_db()
        self.assertFalse(order.is_seen)

    def test_default_and_explicit_date_sort_keep_their_own_tie_breaker(self) -> None:
        first = self._order()
        second = self._order(order_date=timezone.now() - timedelta(hours=1))
        self.assertEqual([item["id"] for item in self._get()["items"]], [first.pk, second.pk])
        self.assertEqual(
            [item["id"] for item in self._get(sort="pickup_date")["items"]],
            [second.pk, first.pk],
        )

    def test_multiple_failed_payments_count_as_one_order_requiring_action(self) -> None:
        order = self._order()
        for status in ("failed", "expired"):
            Payment.objects.create(order=order, amount=order.total, status=status)
        data = self._get(filter="action_required")
        self.assertEqual([item["id"] for item in data["items"]], [order.pk])
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["counts"]["all"], 1)

    def test_split_index_counts_siblings_outside_the_returned_page(self) -> None:
        parent = self._order(is_split_parent=True)
        self._order(split_parent=parent, total=Decimal("1.00"))
        second = self._order(split_parent=parent, total=Decimal("2.00"))
        data = self._get(sort="total", dir="asc", offset="1", limit="1")
        self.assertEqual([item["id"] for item in data["items"]], [second.pk])
        self.assertEqual(data["items"][0]["split_index"], 2)
        self.assertEqual(data["items"][0]["split_total"], 2)
        self.assertEqual(data["total"], 2)


class OrderListParametersTests(FrozenTimeMixin, TwoTenantTestCase):
    def test_invalid_choice_keeps_other_valid_fields_and_presence(self) -> None:
        form = OrderListParametersForm(
            {
                "filter": "unknown",
                "tab": "new",
                "search": "  Brood  ",
                "limit": "7",
                "mark_seen": "0",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertNotIn("filter", form.cleaned_data)
        self.assertEqual(form.cleaned_data["tab"], "new")
        self.assertEqual(form.cleaned_data["search"], "Brood")
        self.assertEqual(form.cleaned_data["limit"], 7)
        self.assertTrue(form.mark_seen)

    def test_integer_parsing_preserves_defaults_caps_zero_and_negative_limit(self) -> None:
        for value, limit, offset in (
            (None, 200, 0),
            ("", 200, 0),
            ("1.0", 200, 0),
            ("onbekend", 200, 0),
            ("0", 0, 0),
            ("-1", -1, 0),
            ("250", 200, 250),
            (" 3 ", 3, 3),
        ):
            with self.subTest(value=value):
                data = {} if value is None else {"limit": value, "offset": value}
                form = OrderListParametersForm(data)
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data["limit"], limit)
                self.assertEqual(form.cleaned_data["offset"], offset)

    def test_shared_multivalues_and_last_list_value_stay_in_original_querydict(self) -> None:
        data = QueryDict(
            "status=pending&status=processing&pickup_location=1&pickup_location=2&limit=4&limit=8"
        )
        form = OrderListParametersForm(data)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["limit"], 8)
        self.assertEqual(data.getlist("status"), ["pending", "processing"])
        self.assertEqual(data.getlist("pickup_location"), ["1", "2"])
        self.assertIs(form.data, data)
        self.assertFalse(form.mark_seen)

    def test_search_only_strips_whitespace_and_choices_are_not_normalized(self) -> None:
        form = OrderListParametersForm(
            {"search": "  brood\x00  ", "tab": " new ", "filter": " per_post "}
        )
        self.assertFalse(form.is_valid())
        self.assertEqual(form.cleaned_data["search"], "brood\x00")
        self.assertNotIn("tab", form.cleaned_data)
        self.assertNotIn("filter", form.cleaned_data)
