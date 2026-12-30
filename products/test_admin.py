"""Tests for product admin."""

from __future__ import annotations

from typing import Any, cast

from django.contrib.admin.sites import AdminSite
from django.contrib.messages import get_messages
from django.contrib.messages.storage.fallback import FallbackStorage
from django.http import HttpRequest
from django.test import RequestFactory, TestCase

from core.models import Tenant
from products.admin import ProductAdmin
from products.forms import ProductAdminForm
from products.models import Product


class ProductAdminFormTest(TestCase):
    """Tests for ProductAdminForm allergen checkboxes."""

    def test_allergen_field_is_multiple_choice(self) -> None:
        """Allergens render as checkboxes, not JSON textarea."""
        from django.forms import CheckboxSelectMultiple

        form = ProductAdminForm()
        self.assertIsInstance(
            form.fields["allergens"].widget,
            CheckboxSelectMultiple,
        )

    def test_allergen_choices_has_14_options(self) -> None:
        """All 14 EU allergens are available as choices."""
        form = ProductAdminForm()
        choices = getattr(form.fields["allergens"], "choices", [])
        self.assertEqual(len(choices), 14)

    def test_form_valid_with_allergens(self) -> None:
        """Form allergens field accepts a list of codes."""
        cleaned = ProductAdminForm().fields["allergens"].clean(["gluten", "milk"])
        self.assertEqual(cleaned, ["gluten", "milk"])

    def test_form_valid_without_allergens(self) -> None:
        """Form with no allergens selected is valid."""
        cleaned = ProductAdminForm().fields["allergens"].clean([])
        self.assertEqual(cleaned, [])


class ProductAdminHintWarningsTest(TestCase):
    """Tests for allergen hint warnings in admin."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.factory = RequestFactory()
        self.admin = ProductAdmin(model=Product, admin_site=AdminSite())

    def _make_request(self) -> HttpRequest:
        """Create a request with message support."""
        request = self.factory.post("/admin/products/product/add/")
        # Add session and messages support
        request.session = cast(Any, "session")
        request._messages = FallbackStorage(request)  # type: ignore[attr-defined]
        return request

    def test_hint_warning_shown_on_mismatch(self) -> None:
        """Warning shown when ingredients contain allergen not selected."""
        product = Product.objects.create(
            name="Test",
            ingredients_text="speltmeel, water, zout",
            allergens=[],
            tenant=self.tenant,
        )
        request = self._make_request()
        self.admin._show_allergen_hints(request, product)
        storage = get_messages(request)
        msgs = [str(m) for m in storage]
        self.assertTrue(
            any("Gluten" in m for m in msgs),
            f"Expected gluten warning in messages: {msgs}",
        )

    def test_no_warning_when_matching(self) -> None:
        """No warnings when allergens match ingredients."""
        product = Product.objects.create(
            name="Test",
            ingredients_text="speltmeel, water, zout",
            allergens=["gluten"],
            tenant=self.tenant,
        )
        request = self._make_request()
        self.admin._show_allergen_hints(request, product)
        storage = get_messages(request)
        msgs = [str(m) for m in storage]
        warning_msgs = [m for m in msgs if "niet aangevinkt" in m]
        self.assertEqual(len(warning_msgs), 0)

    def test_no_warning_without_ingredients(self) -> None:
        """No warnings when ingredients_text is empty."""
        product = Product.objects.create(
            name="Test",
            ingredients_text="",
            allergens=["gluten"],
            tenant=self.tenant,
        )
        request = self._make_request()
        self.admin._show_allergen_hints(request, product)
        storage = get_messages(request)
        msgs = list(storage)
        self.assertEqual(len(msgs), 0)
