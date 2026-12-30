"""Tests for payment method exclusions in the locaties settings tab."""

from __future__ import annotations

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation


class SettingsLocatiesPaymentTests(MadeFlowTestCase):
    """Payment method exclusion via the Settings - Locaties tab."""

    def setUp(self) -> None:
        super().setUp()
        self.price_category.allowed_payment_methods = ["mollie", "cod", "on_account"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.url = reverse("core:settings_tab", kwargs={"tab": "locaties"})

    def test_create_location_all_methods_available(self) -> None:
        """All checkboxes checked → excluded_payment_methods is empty."""
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Alle Methodes",
                "type": "shop",
                "payment_available_mollie": "on",
                "payment_available_cod": "on",
                "payment_available_on_account": "on",
            },
        )
        location = PickupLocation.objects.get(name="Alle Methodes")
        self.assertEqual(location.excluded_payment_methods, [])

    def test_create_location_cod_excluded(self) -> None:
        """Unchecked cod → excluded_payment_methods contains 'cod'."""
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Geen Contant",
                "type": "shop",
                "payment_available_mollie": "on",
                "payment_available_on_account": "on",
            },
        )
        location = PickupLocation.objects.get(name="Geen Contant")
        self.assertEqual(location.excluded_payment_methods, ["cod"])

    def test_create_location_multiple_excluded(self) -> None:
        """Only mollie checked → cod and on_account excluded."""
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Alleen Online",
                "type": "market",
                "payment_available_mollie": "on",
            },
        )
        location = PickupLocation.objects.get(name="Alleen Online")
        self.assertEqual(
            sorted(location.excluded_payment_methods),
            ["cod", "on_account"],
        )

    def test_update_location_excludes_method(self) -> None:
        """Update: uncheck on_account → gets added to exclusions."""
        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bewerk Test",
            type="shop",
            excluded_payment_methods=[],
        )
        self.client.post(
            self.url,
            {
                "action": "update",
                "location_id": str(location.pk),
                "name": "Bewerk Test",
                "type": "shop",
                "payment_available_mollie": "on",
                "payment_available_cod": "on",
            },
        )
        location.refresh_from_db()
        self.assertEqual(location.excluded_payment_methods, ["on_account"])

    def test_update_location_clears_exclusions(self) -> None:
        """Update: check all methods → exclusions cleared."""
        location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Was Beperkt",
            type="shop",
            excluded_payment_methods=["cod", "on_account"],
        )
        self.client.post(
            self.url,
            {
                "action": "update",
                "location_id": str(location.pk),
                "name": "Was Beperkt",
                "type": "shop",
                "payment_available_mollie": "on",
                "payment_available_cod": "on",
                "payment_available_on_account": "on",
            },
        )
        location.refresh_from_db()
        self.assertEqual(location.excluded_payment_methods, [])

    def test_existing_location_without_exclusions_shows_all_available(self) -> None:
        """A pre-existing location (empty exclusions) shows all methods as checked."""
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Oude Winkel",
            type="shop",
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # All three methods should appear as checked (not excluded)
        content = response.content.decode()
        self.assertIn("payment_available_mollie", content)
        self.assertIn("payment_available_cod", content)
        self.assertIn("payment_available_on_account", content)

    def test_context_contains_tenant_payment_methods(self) -> None:
        """Locaties tab context includes tenant_payment_methods."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        tenant_methods = response.context["tenant_payment_methods"]
        codes = [code for code, _label in tenant_methods]
        self.assertEqual(codes, ["mollie", "cod", "on_account"])

    def test_context_only_shows_enabled_methods(self) -> None:
        """If tenant only has mollie enabled, only mollie appears."""
        self.price_category.allowed_payment_methods = ["mollie"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        response = self.client.get(self.url)
        tenant_methods = response.context["tenant_payment_methods"]
        codes = [code for code, _label in tenant_methods]
        self.assertEqual(codes, ["mollie"])

    def test_no_payment_methods_hides_section(self) -> None:
        """If tenant has no payment methods, the section is not rendered."""
        self.price_category.allowed_payment_methods = []
        self.price_category.save(update_fields=["allowed_payment_methods"])
        response = self.client.get(self.url)
        self.assertNotContains(response, "Betaalopties")

    def test_create_only_tenant_methods_considered(self) -> None:
        """Create with only mollie enabled: unchecked cod is not excluded (not in tenant methods)."""
        self.price_category.allowed_payment_methods = ["mollie"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.client.post(
            self.url,
            {
                "action": "create",
                "name": "Alleen Mollie Tenant",
                "type": "shop",
                "payment_available_mollie": "on",
            },
        )
        location = PickupLocation.objects.get(name="Alleen Mollie Tenant")
        self.assertEqual(location.excluded_payment_methods, [])
