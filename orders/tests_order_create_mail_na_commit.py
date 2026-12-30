"""Bestelling aanmaken: een mailfout ná de commit meldt geen "mislukt".

De orderbevestiging gaat via ``transaction.on_commit`` naar de mailqueue. Valt die
publicatie om (broker weg, lokaal zonder Redis), dan staat de bestelling al in de
database. Kreeg de balie dan "Er ging iets mis. Probeer opnieuw.", dan maakte een
tweede klik een dubbele bestelling (eindproef 9 dec 2026). TransactionTestCase,
zodat de commit-hooks echt binnen het verzoek draaien.
"""

from __future__ import annotations

import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import TransactionTestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class OrderCreateMailNaCommitTests(TransactionTestCase):
    def setUp(self) -> None:
        # Een eerdere TransactionTestCase leegt de database (ook de standaardbakkerij uit de
        # migraties); daarom maakt deze test hem zelf aan als hij er niet is.
        tenant, _ = Tenant.objects.get_or_create(
            pk=1, defaults={"name": "Testbakkerij", "slug": "testbakkerij"}
        )
        user = User.objects.create_user(username="balie", password="testpass123")
        TenantStaff.objects.create(user=user, tenant=tenant, role=TenantStaff.ROLE_OWNER)
        vat, _ = VatCategory.objects.get_or_create(
            tenant=tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
        )
        retail, _ = PriceCategory.objects.get_or_create(
            slug="retail", defaults={"name": "Retail", "tenant": tenant}
        )
        self.customer = Customer.objects.create(
            tenant=tenant, name="Test Klant", email="test@example.com"
        )
        self.product = Product.objects.create(
            tenant=tenant, name="Brood", sku="BR001", is_active=True, vat_category=vat
        )
        ProductPrice.objects.create(product=self.product, category=retail, price=Decimal("5.00"))
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=tenant
        )
        self.client.login(username="balie", password="testpass123")

    def test_mailqueue_fout_na_commit_meldt_toch_aangemaakt(self) -> None:
        data = {
            "customer_type": "existing",
            "existing_customer": str(self.customer.pk),
            "pickup_date": "2026-02-20",
            "fulfilment_type": "pickup",
            "pickup_location": str(self.location.pk),
            "payment_method": "cod",
            "notes": "",
            "order_lines_json": json.dumps([{"product_id": self.product.pk, "quantity": 2}]),
        }
        with patch("notifications.email_queue.enqueue.send_email_task") as task:
            task.delay.side_effect = ConnectionError("broker weg")
            response = self.client.post(reverse("orders:create"), data)

        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(response.status_code, 302)
        meldingen = [str(m) for m in get_messages(response.wsgi_request)]
        self.assertNotIn("Er ging iets mis. Probeer opnieuw.", meldingen)
        task.on_failure.assert_called_once()  # het duurzame vangnet kreeg de mail
