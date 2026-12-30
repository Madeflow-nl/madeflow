"""API-tests voor customer_list_api: override-filter, price_category-filter, annotaties.

Dekt het backend-deel van Optie B (#14): `alleen_afwijkend` en `price_category`
als Form-filters, de `has_override`/`deviating_fields`-velden in de JSON,
tenant-isolatie en een N+1-vangnet op de override-annotatie.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import CustomerAccount
from core.constants import CUSTOMER_SORT_KEYS
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Invoice, Order, PickupLocation
from products.models import PriceCategory


class CustomerListApiOverrideTests(MadeFlowTestCase):
    """customer_list_api met alleen_afwijkend + price_category + override-annotaties."""

    def setUp(self) -> None:
        super().setUp()
        self.wholesale = PriceCategory.objects.create(
            tenant=self.tenant, slug="wholesale", name="Wholesale"
        )
        # Retail: één afwijkend, één account-zonder-override.
        self.cust_override = self._customer_with_account(
            "override", self.price_category, fulfilment_mode_override="pickup_only"
        )
        self.cust_plain = self._customer_with_account("plain", self.price_category)
        # Wholesale: één afwijkend (voor combinatie-filter), één zonder account.
        self.cust_override_wholesale = self._customer_with_account(
            "ow", self.wholesale, order_cutoff_days_override=3
        )
        self.cust_no_account = Customer.objects.create(
            tenant=self.tenant,
            name="Geen account",
            email="na@example.com",
            price_category=self.wholesale,
        )

    def _customer_with_account(
        self, suffix: str, price_category: PriceCategory, **override_kwargs: object
    ) -> Customer:
        user = User.objects.create_user(username=f"c-{suffix}", password="x")
        customer = Customer.objects.create(
            tenant=self.tenant,
            name=f"Klant {suffix}",
            email=f"{suffix}@example.com",
            price_category=price_category,
        )
        CustomerAccount.objects.create(
            user=user, customer=customer, tenant=self.tenant, **override_kwargs
        )
        return customer

    def _url(self) -> str:
        return reverse("customers:customer_list_api")

    def _items(self, **params: str) -> list[dict[str, object]]:
        resp = self.client.get(self._url(), params)
        self.assertEqual(resp.status_code, 200)
        items: list[dict[str, object]] = resp.json()["items"]
        return items

    def _query_count(self, **params: str) -> int:
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(self._url(), params)
        return len(ctx.captured_queries)

    def test_alleen_afwijkend_returns_only_overrides(self) -> None:
        ids = {i["id"] for i in self._items(alleen_afwijkend="1")}
        self.assertIn(self.cust_override.pk, ids)
        self.assertIn(self.cust_override_wholesale.pk, ids)
        self.assertNotIn(self.cust_plain.pk, ids)
        self.assertNotIn(self.cust_no_account.pk, ids)

    def test_items_contain_override_fields(self) -> None:
        by_id = {i["id"]: i for i in self._items()}
        override_item = by_id[self.cust_override.pk]
        self.assertIs(override_item["has_override"], True)
        self.assertEqual(override_item["deviating_fields"], ["Bezorgmodus"])
        plain_item = by_id[self.cust_plain.pk]
        self.assertIs(plain_item["has_override"], False)
        self.assertEqual(plain_item["deviating_fields"], [])
        no_account_item = by_id[self.cust_no_account.pk]
        self.assertIs(no_account_item["has_override"], False)
        self.assertEqual(no_account_item["deviating_fields"], [])

    def test_price_category_filter(self) -> None:
        ids = {i["id"] for i in self._items(price_category=str(self.wholesale.pk))}
        self.assertIn(self.cust_override_wholesale.pk, ids)
        self.assertIn(self.cust_no_account.pk, ids)
        self.assertNotIn(self.cust_override.pk, ids)
        self.assertNotIn(self.cust_plain.pk, ids)

    def test_combined_filter_price_category_and_afwijkend(self) -> None:
        ids = {
            i["id"]
            for i in self._items(price_category=str(self.wholesale.pk), alleen_afwijkend="1")
        }
        self.assertEqual(ids, {self.cust_override_wholesale.pk})

    def test_tenant_isolation(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere", slug="ander-api", domain="ander-api.nl", domain_verified=True
        )
        other_cat = PriceCategory.objects.create(tenant=other_tenant, slug="retail", name="Retail")
        other_user = User.objects.create_user(username="other-api", password="x")
        other_customer = Customer.objects.create(
            tenant=other_tenant,
            name="Andere override",
            email="o@example.com",
            price_category=other_cat,
        )
        CustomerAccount.objects.create(
            user=other_user,
            customer=other_customer,
            tenant=other_tenant,
            fulfilment_mode_override="pickup_only",
        )
        ids = {i["id"] for i in self._items(alleen_afwijkend="1")}
        self.assertIn(self.cust_override.pk, ids)
        self.assertNotIn(other_customer.pk, ids)

    def test_override_annotation_no_n_plus_one(self) -> None:
        # Warm-up zet eenmalige auth/sessie-caches; daarna is de query-count stabiel.
        # De override-annotatie haalt alle rijen + accounts in één query op
        # (select_related + Exists), dus extra afwijkende klanten mogen de
        # query-count NIET verhogen.
        self.client.get(self._url(), {"alleen_afwijkend": "1"})
        baseline = self._query_count(alleen_afwijkend="1")
        for index in range(5):
            self._customer_with_account(
                f"extra{index}", self.price_category, fulfilment_mode_override="delivery_only"
            )
        self.assertEqual(self._query_count(alleen_afwijkend="1"), baseline)

    def test_sort_by_has_override_brings_deviating_first(self) -> None:
        items = self._items(sort="has_override", order="desc")
        self.assertTrue(items[0]["has_override"])
        self.assertTrue(items[1]["has_override"])
        self.assertFalse(items[-1]["has_override"])

    def test_sort_by_has_account_brings_accounts_first(self) -> None:
        items = self._items(sort="has_account", order="desc")
        self.assertTrue(items[0]["has_account"])
        self.assertFalse(items[-1]["has_account"])


class CustomerListTwoPathTests(MadeFlowTestCase):
    """COMMIT_4: pad A (lichte sortering) == pad B (zware sortering), incl. saldo.

    `_customer_base_queryset` (pad B) is in deze commit ongewijzigd en is dus de
    referentie voor "oud gedrag"; pad A moet er per klant identiek aan zijn.
    """

    def setUp(self) -> None:
        super().setUp()
        self.today = timezone.localdate()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")

        # Klant met 3 orders (order_count/total_spent/last_order_date).
        self.c_orders = Customer.objects.create(
            tenant=self.tenant,
            name="Anna Orders",
            email="anna@x.nl",
            price_category=self.price_category,
        )
        for i, total in enumerate([Decimal("10.00"), Decimal("20.00"), Decimal("30.00")]):
            Order.objects.create(
                tenant=self.tenant,
                customer=self.c_orders,
                order_number=f"O-{i}",
                order_date=timezone.now(),
                total=total,
                pickup_location=self.location,
            )

        # Klant met onbetaalde factuur + creditnota (saldo-deduplicatie: 100 - 25 = 75).
        self.c_balance = Customer.objects.create(
            tenant=self.tenant,
            name="Bram Balance",
            email="bram@x.nl",
            price_category=self.price_category,
        )
        self._invoice(self.c_balance, Decimal("100.00"))
        self._invoice(self.c_balance, Decimal("-25.00"), is_credit_note=True)

        # Klant zonder orders (nullen).
        self.c_empty = Customer.objects.create(
            tenant=self.tenant,
            name="Cleo Empty",
            email="cleo@x.nl",
            price_category=self.price_category,
        )

        # Klant met account + override (has_account/has_override/deviating_fields).
        user = User.objects.create_user(username="u-ovr", password="x")  # noqa: S106
        self.c_override = Customer.objects.create(
            tenant=self.tenant,
            name="Dirk Override",
            email="dirk@x.nl",
            price_category=self.price_category,
        )
        CustomerAccount.objects.create(
            user=user,
            customer=self.c_override,
            tenant=self.tenant,
            fulfilment_mode_override="pickup_only",
        )

    def _invoice(
        self, customer: Customer, total: Decimal, *, is_credit_note: bool = False
    ) -> Invoice:
        inv = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"INV-{Invoice.objects.count() + 1:04d}",
            invoice_date=self.today,
            due_date=self.today + timedelta(days=30),
            total_excl_vat=total,
            total_vat=Decimal("0"),
            total_incl_vat=total,
            is_paid=False,
            is_credit_note=is_credit_note,
            line_items=[],
            vat_breakdown=[],
            recipient_snapshot={},
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            order_number=f"OINV-{Order.objects.count() + 1:04d}",
            order_date=timezone.now(),
            total=abs(total),
            invoice=inv,
            pickup_location=self.location,
        )
        return inv

    def _items_by_id(self, **params: str) -> dict[int, dict[str, object]]:
        resp = self.client.get(reverse("customers:customer_list_api"), params)
        self.assertEqual(resp.status_code, 200, resp.content)
        return {int(i["id"]): i for i in resp.json()["items"]}

    def test_light_and_heavy_path_identical_json(self) -> None:
        light = self._items_by_id(sort="name")  # pad A
        heavy = self._items_by_id(sort="order_count")  # pad B
        self.assertEqual(set(light), set(heavy))
        for cid in light:
            self.assertEqual(light[cid], heavy[cid], f"pad A != pad B voor klant {cid}")

    def test_balance_dedup_value_on_both_paths(self) -> None:
        for sort in ("name", "outstanding_amount"):
            items = self._items_by_id(sort=sort)
            self.assertEqual(items[self.c_balance.pk]["outstanding_amount"], "75.00")

    def test_empty_customer_zeros_both_paths(self) -> None:
        for sort in ("name", "total_spent"):
            items = self._items_by_id(sort=sort)
            item = items[self.c_empty.pk]
            self.assertEqual(item["order_count"], 0)
            self.assertEqual(item["total_spent"], "0.00")
            self.assertIsNone(item["last_order_date"])
            self.assertEqual(item["outstanding_amount"], "0.00")

    def test_all_sort_keys_return_200(self) -> None:
        for key in CUSTOMER_SORT_KEYS:
            for order in ("asc", "desc"):
                resp = self.client.get(
                    reverse("customers:customer_list_api"), {"sort": key, "order": order}
                )
                self.assertEqual(resp.status_code, 200, f"{key}/{order}")

    def test_light_sort_name_order(self) -> None:
        items = list(self._items_by_id(sort="name", order="asc").values())
        # endpoint geeft items in sort-volgorde; dict.values() bewaart insertion order
        resp = self.client.get(reverse("customers:customer_list_api"), {"sort": "name"})
        names = [i["name"] for i in resp.json()["items"]]
        self.assertEqual(names, sorted(names))
        self.assertTrue(items)  # sanity

    def test_heavy_sort_order_count_desc(self) -> None:
        resp = self.client.get(
            reverse("customers:customer_list_api"), {"sort": "order_count", "order": "desc"}
        )
        counts = [i["order_count"] for i in resp.json()["items"]]
        self.assertEqual(counts, sorted(counts, reverse=True))

    def test_search_identical_on_both_paths(self) -> None:
        light = self._items_by_id(sort="name", search="Bram")
        heavy = self._items_by_id(sort="order_count", search="Bram")
        self.assertEqual(set(light), set(heavy))
        self.assertEqual(set(light), {self.c_balance.pk})
