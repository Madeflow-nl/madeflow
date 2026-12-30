"""Productsuggesties en herhaalopties blijven dezelfde checkoutcontext leveren."""

import json
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.db.models import QuerySet
from django.http import HttpResponse
from django.test import RequestFactory

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from products.models import Product, ProductCategory, ProductPrice
from shop.services.checkout_context import (
    build_checkout_recurring_options,
    build_checkout_upsell_products,
)
from shop.views.checkout import checkout


class CheckoutPresentationTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.category = ProductCategory.objects.create(tenant=self.tenant, name="Suggesties")
        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.upsell_category = self.category
        self.brandkit.save()
        self.random_calls = 0

    def product(self, name: str, **fields: Any) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=name, **fields)
        product.categories.add(self.category)
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.95")
        )
        return product

    def controlled_random(self) -> Any:
        original = QuerySet.order_by

        def order(queryset: QuerySet[Any], *fields: str) -> QuerySet[Any]:
            if queryset.model is Product and fields == ("?",):
                self.random_calls += 1
                return original(queryset, "pk")
            return original(queryset, *fields)

        return patch.object(QuerySet, "order_by", order)

    def page_context(self) -> dict[str, Any]:
        request = RequestFactory().get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = self.user
        with patch("shop.views.checkout.render", return_value=HttpResponse()) as render:
            checkout(request)
        return dict(render.call_args.args[2])

    def test_upsell_keeps_filters_random_order_two_rows_and_exact_values(self) -> None:
        self.product("Inactief", is_active=False)
        self.product("Verzendkosten", is_shipping_fee=True)
        unavailable = self.product("Niet beschikbaar")
        unavailable.prices.update(is_available=False)
        foreign = Product.objects.create(tenant=self.other_tenant, name="Andere bakker")
        # Ook bij een vervuilde categorierelatie moet de tenantfilter blijven gelden.
        foreign.categories.add(self.category)
        ProductPrice.objects.create(
            product=foreign,
            category=self.other_price_category,
            price=Decimal("1.00"),
        )
        first = self.product("Eerste")
        second = self.product("Gratis", image="products/test.png")
        second.prices.update(price=Decimal("0.00"))
        self.product("Derde")
        with self.controlled_random():
            context = self.page_context()
        self.assertEqual(self.random_calls, 1)
        self.assertEqual(
            json.loads(context["upsell_products"]),
            [
                {"id": first.pk, "name": "Eerste", "price": "3.950000", "image": None},
                {"id": second.pk, "name": "Gratis", "price": "0.00", "image": second.image.url},
            ],
        )

    def test_no_category_or_no_eligible_products_keeps_none_in_template(self) -> None:
        self.assertIsNone(self.page_context()["upsell_products"])
        self.brandkit.upsell_category = None
        self.brandkit.save()
        self.assertIsNone(self.page_context()["upsell_products"])

    def test_recurring_options_preserve_all_values_and_template_keys(self) -> None:
        recurring: dict[str, bool | int | str | None] = {
            "can_start_recurring": True,
            "recurring_blocked_reason": "Bestaande reden",
            "direct_debit_available": True,
            "recurring_customer_id": 123,
            "recurring_requires_activation": False,
            "recurring_has_valid_mandate": False,
            "recurring_has_pending_mandate": True,
            "recurring_niets_te_betalen": True,
        }
        with patch("shop.views.checkout._recurring_context", return_value=recurring) as build:
            context = self.page_context()
        build.assert_called_once_with(self.tenant, None, context["fulfilment_mode"])
        self.assertEqual(
            json.loads(context["recurring_options_json"]),
            {
                "canStart": True,
                "directDebitAvailable": True,
                "customerId": 123,
                "requiresActivation": False,
                "hasValidMandate": False,
                "hasPendingMandate": True,
                "allowsOnAccount": False,
                "nietsTeBetalen": True,
            },
        )
        for key, value in recurring.items():
            self.assertEqual(context[key], value)

    def test_build_checkout_upsell_products_preserves_query_cost(self) -> None:
        with self.assertNumQueries(0):
            self.assertEqual(build_checkout_upsell_products(self.tenant, None), [])
        with self.assertNumQueries(1):
            self.assertEqual(build_checkout_upsell_products(self.tenant, self.category.pk), [])
        self.product("Eerste")
        with self.assertNumQueries(2):
            self.assertEqual(len(build_checkout_upsell_products(self.tenant, self.category.pk)), 1)
        self.product("Tweede")
        self.product("Derde")
        with self.assertNumQueries(3):
            self.assertEqual(len(build_checkout_upsell_products(self.tenant, self.category.pk)), 2)

    def test_build_checkout_recurring_options_keeps_false_none_and_account_flag(self) -> None:
        recurring: dict[str, bool | int | str | None] = {
            "can_start_recurring": False,
            "direct_debit_available": False,
            "recurring_customer_id": None,
            "recurring_requires_activation": False,
            "recurring_has_valid_mandate": False,
            "recurring_has_pending_mandate": False,
            "recurring_niets_te_betalen": False,
        }
        before = dict(recurring)
        with self.assertNumQueries(0):
            result = build_checkout_recurring_options(recurring, True)
        self.assertEqual(
            result,
            {
                "canStart": False,
                "directDebitAvailable": False,
                "customerId": None,
                "requiresActivation": False,
                "hasValidMandate": False,
                "hasPendingMandate": False,
                "allowsOnAccount": True,
                "nietsTeBetalen": False,
            },
        )
        self.assertEqual(recurring, before)
