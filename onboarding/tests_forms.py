"""Dedicated tests voor onboarding/forms.py (Tier 2.5 forms).

Conform CLAUDE.md werkwijze-regel "Form/Serializer tests: verplicht in
dezelfde commit".
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from core.models.tenant import validate_domain_hostname
from core.test_base import MadeFlowTestCase

from .forms import (
    BusinessForm,
    DomainForm,
    LocationForm,
    OnboardingReviewsForm,
    ProductCreateForm,
)


class OnboardingReviewsFormTests(MadeFlowTestCase):
    def test_valid_place_id(self) -> None:
        form = OnboardingReviewsForm({"google_place_id": "ChIJxyz123"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["google_place_id"], "ChIJxyz123")

    def test_valid_empty(self) -> None:
        # required=False: lege waarde is valid (clearing the place ID)
        form = OnboardingReviewsForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["google_place_id"], "")

    def test_invalid_over_max_length(self) -> None:
        form = OnboardingReviewsForm({"google_place_id": "x" * 101}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("google_place_id", form.errors)


class LocationFormAllowsCodTests(MadeFlowTestCase):
    """Tests voor allows_cod veld dat in Tier 2.5 aan LocationForm is toegevoegd."""

    def test_allows_cod_true(self) -> None:
        form = LocationForm(
            {"name": "Testlocatie", "address": "Straat 1", "type": "shop", "allows_cod": "on"}
        )
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["allows_cod"])

    def test_allows_cod_absent_defaults_false(self) -> None:
        form = LocationForm({"name": "Testlocatie", "address": "Straat 1", "type": "shop"})
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["allows_cod"])


class ProductCreateFormTests(MadeFlowTestCase):
    def test_valid_name_only(self) -> None:
        form = ProductCreateForm({"name": "Boterkoek"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["name"], "Boterkoek")
        self.assertEqual(form.cleaned_data["category"], "")
        self.assertIsNone(form.cleaned_data["vat_category_id"])

    def test_valid_all_static_fields(self) -> None:
        from products.models import VatCategory

        vat = VatCategory.objects.filter(tenant=self.tenant).first()
        form = ProductCreateForm(
            {
                "name": "Roggebrood",
                "category": "Brood",
                "short_description": "Stevig roggebrood",
                "weight_display": "800 g",
                "vat_category_id": str(vat.pk) if vat else "",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["short_description"], "Stevig roggebrood")
        self.assertEqual(form.cleaned_data["weight_display"], "800 g")

    def test_invalid_short_description_over_limit(self) -> None:
        form = ProductCreateForm(
            {"name": "Brood", "short_description": "x" * 161},
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("short_description", form.errors)

    def test_invalid_missing_name(self) -> None:
        form = ProductCreateForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)
        self.assertIn("Naam is verplicht", form.errors["name"])

    def test_clean_vat_category_id_rejects_nonexistent(self) -> None:
        form = ProductCreateForm({"name": "Test", "vat_category_id": "99999"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["vat_category_id"])


class BusinessFormOrderPrefixTests(MadeFlowTestCase):
    """De bestelprefix is bewerkbaar in de bedrijfsstap (genormaliseerd)."""

    def _base(self) -> dict[str, str]:
        return {
            "company_name": "Bakkerij Test",
            "company_address": "Broodstraat 1",
            "company_postcode": "1234AB",
            "company_city": "Amsterdam",
            "company_phone": "0612345678",
            "notification_email": "info@test.nl",
        }

    def test_order_prefix_uppercased(self) -> None:
        data = {**self._base(), "order_prefix": "kek"}
        form = BusinessForm(data, instance=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["order_prefix"], "KEK")

    def test_empty_prefix_defaults_to_blu(self) -> None:
        data = {**self._base(), "order_prefix": ""}
        form = BusinessForm(data, instance=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["order_prefix"], "BLU")

    def test_prefix_over_max_length_rejected(self) -> None:
        data = {**self._base(), "order_prefix": "TOOLONG"}
        form = BusinessForm(data, instance=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("order_prefix", form.errors)

    def test_prefix_invalid_chars_rejected(self) -> None:
        # Zelfde regel als de backoffice (^[A-Z0-9]{2,5}$): koppelteken mag niet.
        data = {**self._base(), "order_prefix": "K-E"}
        form = BusinessForm(data, instance=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("order_prefix", form.errors)

    def test_prefix_too_short_rejected(self) -> None:
        data = {**self._base(), "order_prefix": "K"}
        form = BusinessForm(data, instance=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("order_prefix", form.errors)


class ValidateDomainHostnameTests(SimpleTestCase):
    """De hostname-validator: DNS-veilig, geen MadeFlow-infra, geen netwerk-call."""

    def test_valid_hostnames(self) -> None:
        for host in ("jouwbakkerij.nl", "de-gouden-aar.nl", "sub.domain.co.uk"):
            validate_domain_hostname(host)  # raises niets

    def test_underscore_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            validate_domain_hostname("jouw_bakkerij.nl")

    def test_no_tld_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            validate_domain_hostname("localhost")

    def test_empty_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            validate_domain_hostname("   ")

    def test_madeflow_rejected(self) -> None:
        for host in ("madeflow.nl", "foo.madeflow.nl"):
            with self.assertRaises(ValidationError):
                validate_domain_hostname(host)

    def test_backoffice_prefix_rejected(self) -> None:
        with self.assertRaises(ValidationError):
            validate_domain_hostname("backoffice.jouwbakkerij.nl")

    def test_scheme_or_path_rejected(self) -> None:
        for bad in ("https://jouwbakkerij.nl", "jouwbakkerij.nl/shop", "jouw bakkerij.nl"):
            with self.assertRaises(ValidationError):
                validate_domain_hostname(bad)


class DomainFormTests(SimpleTestCase):
    """De Domein-stap-form: keuze + hostname-capture (geen domain_verified)."""

    def test_staging_choice_needs_no_domain(self) -> None:
        form = DomainForm({"domain_choice": "staging", "domain": ""})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["domain"], "")

    def test_subdomain_valid_normalizes(self) -> None:
        form = DomainForm({"domain_choice": "subdomain", "domain": "  DeGoudenAar.NL "})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["domain"], "degoudenaar.nl")

    def test_subdomain_requires_domain(self) -> None:
        form = DomainForm({"domain_choice": "subdomain", "domain": ""})
        self.assertFalse(form.is_valid())
        self.assertIn("domain", form.errors)

    def test_full_rejects_bad_hostname(self) -> None:
        form = DomainForm({"domain_choice": "full", "domain": "geen domein"})
        self.assertFalse(form.is_valid())
        self.assertIn("domain", form.errors)

    def test_madeflow_domain_rejected(self) -> None:
        form = DomainForm({"domain_choice": "full", "domain": "foo.madeflow.nl"})
        self.assertFalse(form.is_valid())
        self.assertIn("domain", form.errors)
