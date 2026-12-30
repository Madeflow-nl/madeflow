"""Ordertaal bij checkout en backofficeaanmaak (COMMIT_49)."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import Product, ProductPrice


@override_settings(TURNSTILE_ENABLED=False, ALLOWED_HOSTS=["*"])
class OrderCreationLanguageTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.domain = "taalbakker.nl"
        self.tenant.save(update_fields=["language_pack", "domain"])
        self.price_category.allowed_payment_methods = ["cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )

    def pickup_date(self) -> date:
        return timezone.localdate() + timedelta(days=2)

    def post(self, language: str, key: str) -> Any:
        client = APIClient()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        payload = {
            "customer_name": "Gast Klant",
            "customer_email": "gast@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": self.pickup_date().isoformat(),
            "pickup_location_id": self.location.pk,
            "idempotency_key": key,
        }
        return client.post("/api/orders/", payload, format="json", HTTP_HOST="taalbakker.nl")

    def create(self, **extra: Any) -> Order:
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.pk, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            pickup_date=self.pickup_date(),
            pickup_location=self.location,
            skip_capacity_check=True,
            **extra,
        )
        return order

    def test_french_guest_checkout_and_identical_replay_keep_the_language(self) -> None:
        key = str(uuid.uuid4())
        first = self.post("fr", key)
        self.assertEqual(first.status_code, 201, first.content)
        order = Order.objects.get(idempotency_key=key)
        self.assertEqual(order.language, "fr")
        replay = self.post("en", key)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(Order.objects.filter(idempotency_key=key).count(), 1)
        order.refresh_from_db()
        self.assertEqual(order.language, "fr")

    def test_backoffice_uses_customer_preference_never_staff_language(self) -> None:
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        self.assertEqual(self.create().language, "de")
        self.customer.language_preference = ""
        self.customer.save(update_fields=["language_preference"])
        self.assertEqual(self.create().language, "nl")

    def test_unreleased_or_unknown_choice_writes_nothing(self) -> None:
        before = Order.objects.count()
        for value in ("es", "xx"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.create(language=value)
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        with self.assertRaises(ValueError):
            self.create(language="fr")
        self.assertEqual(Order.objects.count(), before)

    def test_nl_only_tenant_keeps_legacy_dutch_even_with_foreign_preference(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        self.customer.language_preference = "fr"
        self.customer.save(update_fields=["language_preference"])
        self.assertEqual(self.create().language, "nl")
        self.assertEqual(self.create(language="nl").language, "nl")
