"""Auto-gesplitst uit api/tests.py (3.2.4a tests-package split, 2026-05-03).

Imports zijn breed overgenomen uit het origineel; ruff trimt ongebruikte
tijdens pre-commit.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Tenant, TenantStaff
from products.models import (
    Product,
    ProductOption,
)


class ProductOptionAPITest(TestCase):
    """Test option CRUD via API."""

    def setUp(self) -> None:
        self.api_client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="admin", password="admin")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.api_client.force_authenticate(user=self.user)
        self.product = Product.objects.create(
            name="Brood", sku="BR01", is_active=True, tenant=self.tenant
        )

    def test_create_option(self) -> None:
        """POST creates option on product."""
        response = self.api_client.post(
            f"/api/products/manage/{self.product.pk}/options/",
            {"name": "Gesneden", "price_adjustment": "0.50", "is_active": True},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["name"], "Gesneden")
        self.assertEqual(ProductOption.objects.filter(product=self.product).count(), 1)

    def test_list_options(self) -> None:
        """GET lists options for product."""
        ProductOption.objects.create(
            product=self.product, name="A", price_adjustment=Decimal("0.00"), is_active=True
        )
        ProductOption.objects.create(
            product=self.product, name="B", price_adjustment=Decimal("1.00"), is_active=True
        )
        response = self.api_client.get(f"/api/products/manage/{self.product.pk}/options/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 2)

    def test_delete_option(self) -> None:
        """DELETE removes option."""
        opt = ProductOption.objects.create(
            product=self.product, name="Temp", price_adjustment=Decimal("0.00"), is_active=True
        )
        response = self.api_client.delete(
            f"/api/products/manage/{self.product.pk}/options/{opt.pk}/"
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(ProductOption.objects.filter(product=self.product).count(), 0)

    def test_toggle_active(self) -> None:
        """PATCH toggles is_active."""
        opt = ProductOption.objects.create(
            product=self.product, name="Toggle", price_adjustment=Decimal("0.00"), is_active=True
        )
        response = self.api_client.patch(
            f"/api/products/manage/{self.product.pk}/options/{opt.pk}/",
            {"is_active": False},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        opt.refresh_from_db()
        self.assertFalse(opt.is_active)

    def test_option_default_price_zero(self) -> None:
        """Option without price_adjustment defaults to 0."""
        response = self.api_client.post(
            f"/api/products/manage/{self.product.pk}/options/",
            {"name": "Gratis optie"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        opt = ProductOption.objects.get(pk=response.json()["id"])
        self.assertEqual(opt.price_adjustment, Decimal("0.00"))
