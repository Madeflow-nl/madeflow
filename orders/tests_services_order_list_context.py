"""Bulkcontext blijft begrensd tot de tenant en gebruikt geen query per rij."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from orders.services.order_list_context import build_order_list_context, select_order_list_page


class OrderListContextTests(FrozenTimeMixin, TwoTenantTestCase):
    def _order(self, **overrides: Any) -> Order:
        values: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
        }
        values.update(overrides)
        return Order.objects.create(**values)

    def _page(self, *orders: Order) -> list[Order]:
        return list(
            Order.objects.for_tenant(self.tenant)
            .filter(pk__in=[order.pk for order in orders])
            .select_related("schedule_link__schedule")
            .prefetch_related("lines", "split_children")
        )

    def test_missing_parent_keeps_full_split_index_in_two_queries(self) -> None:
        parent = self._order(is_split_parent=True)
        first = self._order(split_parent=parent)
        second = self._order(split_parent=parent)
        page = self._page(second, *[self._order() for _ in range(10)])
        with self.assertNumQueries(2):
            context = build_order_list_context(page, tenant=self.tenant)
        self.assertEqual(context.split_positions, {first.pk: (1, 2), second.pk: (2, 2)})
        self.assertFalse(context.slots_enabled)
        self.assertEqual(context.shipping, {})

    def test_missing_parent_lookup_cannot_load_another_tenants_children(self) -> None:
        parent = self._order(
            tenant=self.other_tenant, customer=self.other_customer, is_split_parent=True
        )
        self._order(tenant=self.other_tenant, customer=self.other_customer, split_parent=parent)
        child = self._order(split_parent=parent)
        page = self._page(child)
        with self.assertNumQueries(1):
            context = build_order_list_context(page, tenant=self.tenant)
        self.assertEqual(context.split_positions, {})

    def test_foreign_page_is_rejected_before_queries(self) -> None:
        foreign = self._order(tenant=self.other_tenant, customer=self.other_customer)
        with self.assertNumQueries(0), self.assertRaises(ValueError):
            build_order_list_context([foreign], tenant=self.tenant)

    def test_custom_text_uses_first_five_nonblank_values_without_queries(self) -> None:
        order = self._order()
        for text in (" ", " Een ", "Twee", "Drie", "Vier", "Vijf", "Zes"):
            OrderLine.objects.create(
                order=order,
                product=None,
                quantity=1,
                unit_price=Decimal("1.00"),
                total_price=Decimal("1.00"),
                custom_text=text,
            )
        page = self._page(order)
        with self.assertNumQueries(0):
            context = build_order_list_context(page, tenant=self.tenant)
        self.assertEqual(context.custom_text, {order.pk: "Een · Twee · Drie · Vier · Vijf"})

    def test_prefetched_parent_does_not_add_queries(self) -> None:
        parent = self._order(is_split_parent=True)
        child = self._order(split_parent=parent)
        page = self._page(parent, child)
        with self.assertNumQueries(0):
            context = build_order_list_context(page, tenant=self.tenant)
        self.assertEqual(context.split_positions, {child.pk: (1, 1)})

    def test_page_selection_counts_before_tab_search_and_pagination(self) -> None:
        wanted = self._order(status="pending", billing_name="Zoek")
        self._order(status="processing", notes="Opmerking", billing_name="Zoek")
        self._order(status="pending", billing_name="Anders")
        self._order(tenant=self.other_tenant, customer=self.other_customer, status="pending")
        result = select_order_list_page(
            Order.objects.for_tenant(self.tenant),
            tenant=self.tenant,
            action_filter="",
            per_post_step="",
            tab="new",
            search="Zoek",
            limit=1,
            offset=0,
        )
        self.assertEqual([order.pk for order in result.orders], [wanted.pk])
        self.assertEqual(result.total, 1)
        self.assertEqual(result.counts, {"all": 3, "new": 2, "remarks": 1, "cod_ready_overdue": 0})
        with self.assertNumQueries(0):
            build_order_list_context(result.orders, tenant=self.tenant)
        wanted.refresh_from_db()
        self.assertFalse(wanted.is_seen)

    def test_page_selection_cannot_cross_the_required_tenant(self) -> None:
        self._order(tenant=self.other_tenant, customer=self.other_customer, status="processing")
        result = select_order_list_page(
            Order.objects.for_tenant(self.other_tenant),
            tenant=self.tenant,
            action_filter="",
            per_post_step="",
            tab="",
            search="",
            limit=200,
            offset=0,
        )
        self.assertEqual(result.orders, [])
        self.assertEqual(result.total, 0)
        self.assertEqual(result.counts["all"], 0)
