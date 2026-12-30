"""Tests for the Tenant model."""

from __future__ import annotations

from datetime import date, time, timedelta

from django.core.exceptions import ValidationError
from django.test import TestCase

from core.models import Tenant
from products.models import ProductCategory


class TenantModelTest(TestCase):
    """Tests for the Tenant model."""

    def setUp(self) -> None:
        super().setUp()
        # Domain tests assume verified state; unverified path is tested
        # in TenantDomainVerifiedTests (tests_tenant_domain.py).
        tenant = Tenant.objects.get(pk=1)
        tenant.domain_verified = True
        tenant.save(update_fields=["domain_verified"])

    def test_default_tenant_exists(self) -> None:
        """Default tenant is created by data migration."""
        tenant = Tenant.objects.get(slug="default")
        assert tenant.name == "Default"

    def test_str_returns_name(self) -> None:
        """__str__ returns the tenant name."""
        tenant = Tenant.objects.get(slug="default")
        assert str(tenant) == "Default"

    def test_can_create_second_tenant(self) -> None:
        """Multiple tenants can coexist."""
        second = Tenant.objects.create(name="Second", slug="second")
        assert second.pk is not None
        assert Tenant.objects.count() == 2

    def test_multiple_tenants_coexist(self) -> None:
        """Two tenants exist independently in the database."""
        Tenant.objects.create(name="Bakkerij B", slug="bakkerij-b")
        assert Tenant.objects.filter(slug="default").exists()
        assert Tenant.objects.filter(slug="bakkerij-b").exists()
        assert Tenant.objects.count() == 2

    def test_can_update_existing_tenant(self) -> None:
        """Updating the existing tenant works fine."""
        tenant = Tenant.objects.get(slug="default")
        tenant.name = "My Bakery"
        tenant.save()
        tenant.refresh_from_db()
        assert tenant.name == "My Bakery"

    def test_load_returns_singleton(self) -> None:
        """Tenant.load() returns the singleton instance."""
        tenant = Tenant.load()
        assert tenant.slug == "default"

    def test_cutoff_time_nullable(self) -> None:
        """Tenant without cutoff_time has None."""
        tenant = Tenant.objects.get(slug="default")
        self.assertIsNone(tenant.cutoff_time)

    def test_cutoff_time_can_be_set(self) -> None:
        """cutoff_time can be set and retrieved."""
        tenant = Tenant.objects.get(slug="default")
        tenant.cutoff_time = time(18, 0)
        tenant.save()
        tenant.refresh_from_db()
        self.assertEqual(tenant.cutoff_time, time(18, 0))

    def test_order_cutoff_days_default(self) -> None:
        """order_cutoff_days defaults to 1."""
        tenant = Tenant.load()
        self.assertEqual(tenant.order_cutoff_days, 1)

    def test_order_cutoff_days_max_7(self) -> None:
        """order_cutoff_days cannot exceed 7."""
        tenant = Tenant.load()
        tenant.order_cutoff_days = 8
        with self.assertRaises(ValidationError) as ctx:
            tenant.save()
        self.assertIn("order_cutoff_days", str(ctx.exception))

    def test_order_cutoff_days_valid_values(self) -> None:
        """order_cutoff_days can be 0-7."""
        tenant = Tenant.load()
        for days in [0, 1, 5, 7]:
            tenant.order_cutoff_days = days
            tenant.save()
            tenant.refresh_from_db()
            self.assertEqual(tenant.order_cutoff_days, days)

    def test_vacation_mode_requires_start_date(self) -> None:
        """vacation_mode=True requires vacation_start."""
        tenant = Tenant.load()
        tenant.vacation_mode = True
        tenant.vacation_start = None
        tenant.vacation_end = date.today() + timedelta(days=7)
        with self.assertRaises(ValidationError) as ctx:
            tenant.save()
        self.assertIn("vacation_start", str(ctx.exception))

    def test_vacation_mode_requires_end_date(self) -> None:
        """vacation_mode=True requires vacation_end."""
        tenant = Tenant.load()
        tenant.vacation_mode = True
        tenant.vacation_start = date.today()
        tenant.vacation_end = None
        with self.assertRaises(ValidationError) as ctx:
            tenant.save()
        self.assertIn("vacation_end", str(ctx.exception))

    def test_vacation_end_must_be_after_start(self) -> None:
        """vacation_end must be after vacation_start."""
        tenant = Tenant.load()
        tenant.vacation_mode = True
        tenant.vacation_start = date.today() + timedelta(days=7)
        tenant.vacation_end = date.today()  # Before start
        with self.assertRaises(ValidationError) as ctx:
            tenant.save()
        self.assertIn("vacation_end", str(ctx.exception))

    def test_vacation_mode_valid(self) -> None:
        """vacation_mode with valid dates saves successfully."""
        tenant = Tenant.load()
        tenant.vacation_mode = True
        tenant.vacation_start = date.today()
        tenant.vacation_end = date.today() + timedelta(days=7)
        tenant.vacation_message = "We zijn met vakantie!"
        tenant.save()
        tenant.refresh_from_db()
        self.assertTrue(tenant.vacation_mode)
        self.assertEqual(tenant.vacation_message, "We zijn met vakantie!")

    def test_vacation_mode_off_no_validation(self) -> None:
        """vacation_mode=False doesn't require dates."""
        tenant = Tenant.load()
        tenant.vacation_mode = False
        tenant.vacation_start = None
        tenant.vacation_end = None
        tenant.save()  # Should not raise
        tenant.refresh_from_db()
        self.assertFalse(tenant.vacation_mode)

    def test_tenant_company_details_fields_exist(self) -> None:
        """New company detail fields are accessible."""
        tenant = Tenant.load()
        assert tenant.company_postcode == ""
        assert tenant.company_city == ""
        assert tenant.company_phone == ""

    def test_tenant_company_details_saveable(self) -> None:
        """Company detail fields can be saved."""
        tenant = Tenant.load()
        tenant.company_postcode = "1234 AB"
        tenant.company_city = "Amsterdam"
        tenant.company_phone = "+31612345678"
        tenant.save()
        tenant.refresh_from_db()
        assert tenant.company_postcode == "1234 AB"
        assert tenant.company_city == "Amsterdam"
        assert tenant.company_phone == "+31612345678"

    def test_company_fields(self) -> None:
        """Company fields can be set and retrieved."""
        tenant = Tenant.load()
        tenant.company_name = "Bakkerij Koekenhuis"
        tenant.company_address = "Broodstraat 1, 1234 AB Utrecht"
        tenant.kvk_number = "12345678"
        tenant.btw_number = "NL123456789B01"
        tenant.iban = "NL91ABNA0417164300"
        tenant.notification_email = "info@koekenhuis.example"
        tenant.save()
        tenant.refresh_from_db()

        self.assertEqual(tenant.company_name, "Bakkerij Koekenhuis")
        self.assertEqual(tenant.company_address, "Broodstraat 1, 1234 AB Utrecht")
        self.assertEqual(tenant.kvk_number, "12345678")
        self.assertEqual(tenant.btw_number, "NL123456789B01")
        self.assertEqual(tenant.iban, "NL91ABNA0417164300")
        self.assertEqual(tenant.notification_email, "info@koekenhuis.example")

    def test_reviews_enabled_default_false(self) -> None:
        """reviews_enabled defaults to False."""
        tenant = Tenant.load()
        self.assertFalse(tenant.reviews_enabled)

    def test_social_fields(self) -> None:
        """Social media fields can be set and retrieved."""
        tenant = Tenant.load()
        tenant.social_instagram = "https://instagram.com/koekenhuis"
        tenant.social_facebook = "https://facebook.com/koekenhuis"
        tenant.social_tiktok = "https://tiktok.com/@koekenhuis"
        tenant.save()
        tenant.refresh_from_db()

        self.assertEqual(tenant.social_instagram, "https://instagram.com/koekenhuis")
        self.assertEqual(tenant.social_facebook, "https://facebook.com/koekenhuis")
        self.assertEqual(tenant.social_tiktok, "https://tiktok.com/@koekenhuis")

    def test_legal_fields(self) -> None:
        """Legal page fields can be set and retrieved."""
        tenant = Tenant.load()
        tenant.legal_terms_title = "Onze Voorwaarden"
        tenant.legal_terms_content = "Artikel 1..."
        tenant.legal_privacy_title = "Privacy"
        tenant.legal_privacy_content = "Wij respecteren..."
        tenant.legal_cookies_title = "Cookies"
        tenant.legal_cookies_content = "Wij gebruiken..."
        tenant.save()
        tenant.refresh_from_db()

        self.assertEqual(tenant.legal_terms_title, "Onze Voorwaarden")
        self.assertEqual(tenant.legal_terms_content, "Artikel 1...")
        self.assertEqual(tenant.legal_privacy_title, "Privacy")
        self.assertEqual(tenant.legal_privacy_content, "Wij respecteren...")
        self.assertEqual(tenant.legal_cookies_title, "Cookies")
        self.assertEqual(tenant.legal_cookies_content, "Wij gebruiken...")

    def test_legal_fields_default_titles(self) -> None:
        """Legal fields have correct default titles."""
        tenant = Tenant.load()
        self.assertEqual(tenant.legal_terms_title, "Algemene voorwaarden")
        self.assertEqual(tenant.legal_privacy_title, "Privacyverklaring")
        self.assertEqual(tenant.legal_cookies_title, "Cookiebeleid")

    def test_production_lead_days_default(self) -> None:
        """production_lead_days defaults to 0."""
        tenant = Tenant.load()
        self.assertEqual(tenant.production_lead_days, 0)

    def test_production_lead_days_max_7(self) -> None:
        """production_lead_days cannot exceed 7."""
        tenant = Tenant.load()
        tenant.production_lead_days = 8
        with self.assertRaises(ValidationError):
            tenant.full_clean()

    def test_mailgun_domain_default_empty(self) -> None:
        """mailgun_domain defaults to empty string."""
        tenant = Tenant.load()
        self.assertEqual(tenant.mailgun_domain, "")

    def test_notification_preference_default_both(self) -> None:
        """notification_preference defaults to 'both'."""
        tenant = Tenant.load()
        self.assertEqual(tenant.notification_preference, "both")

    def test_notification_preference_choices(self) -> None:
        """All three notification_preference choices are valid."""
        tenant = Tenant.load()
        for choice in ["email", "inbox", "both"]:
            tenant.notification_preference = choice
            tenant.save()
            tenant.refresh_from_db()
            self.assertEqual(tenant.notification_preference, choice)

    def test_mailgun_domain_saveable(self) -> None:
        """mailgun_domain can be saved and retrieved."""
        tenant = Tenant.load()
        tenant.mailgun_domain = "mg.koekenhuis.example"
        tenant.save()
        tenant.refresh_from_db()
        self.assertEqual(tenant.mailgun_domain, "mg.koekenhuis.example")

    # === Hosting mode & domain helper methods ===

    def test_hosting_mode_default_full(self) -> None:
        """hosting_mode defaults to 'full'."""
        tenant = Tenant.load()
        self.assertEqual(tenant.hosting_mode, Tenant.HOSTING_FULL)

    def test_get_shop_domain_full_mode(self) -> None:
        """get_shop_domain() returns bare domain for full hosting."""
        tenant = Tenant.load()
        tenant.domain = "koekenhuis.example"
        tenant.hosting_mode = Tenant.HOSTING_FULL
        self.assertEqual(tenant.get_shop_domain(), "koekenhuis.example")

    def test_get_shop_domain_module_mode(self) -> None:
        """get_shop_domain() returns bestellen. prefixed domain for module hosting."""
        tenant = Tenant.load()
        tenant.domain = "korenschoof.example"
        tenant.hosting_mode = Tenant.HOSTING_MODULE
        self.assertEqual(tenant.get_shop_domain(), "bestellen.korenschoof.example")

    def test_get_backoffice_domain_full_mode(self) -> None:
        """get_backoffice_domain() returns backoffice.{domain} in full mode."""
        tenant = Tenant.load()
        tenant.domain = "koekenhuis.example"
        tenant.hosting_mode = Tenant.HOSTING_FULL
        self.assertEqual(tenant.get_backoffice_domain(), "backoffice.koekenhuis.example")

    def test_get_backoffice_domain_module_mode(self) -> None:
        """get_backoffice_domain() returns backoffice.{domain} in module mode."""
        tenant = Tenant.load()
        tenant.domain = "korenschoof.example"
        tenant.hosting_mode = Tenant.HOSTING_MODULE
        self.assertEqual(tenant.get_backoffice_domain(), "backoffice.korenschoof.example")

    def test_get_shop_url(self) -> None:
        """get_shop_url() returns https:// + correct shop domain."""
        tenant = Tenant.load()
        tenant.domain = "koekenhuis.example"
        tenant.hosting_mode = Tenant.HOSTING_FULL
        self.assertEqual(tenant.get_shop_url(), "https://koekenhuis.example")

        tenant.hosting_mode = Tenant.HOSTING_MODULE
        self.assertEqual(tenant.get_shop_url(), "https://bestellen.koekenhuis.example")

    def test_get_backoffice_url(self) -> None:
        """get_backoffice_url() returns https:// + backoffice domain."""
        tenant = Tenant.load()
        tenant.domain = "koekenhuis.example"
        self.assertEqual(tenant.get_backoffice_url(), "https://backoffice.koekenhuis.example")

    def test_load_returns_correct_hosting_mode(self) -> None:
        """Tenant.load() returns tenant with correct hosting_mode after save."""
        tenant = Tenant.load()
        tenant.domain = "koekenhuis.example"
        tenant.hosting_mode = Tenant.HOSTING_MODULE
        tenant.save()

        loaded = Tenant.load()
        self.assertEqual(loaded.hosting_mode, Tenant.HOSTING_MODULE)
        self.assertEqual(loaded.get_shop_domain(), "bestellen.koekenhuis.example")

    def test_b2b_upsell_category_nullable(self) -> None:
        """b2b_upsell_category is nullable — None is valid."""
        tenant = Tenant.load()
        self.assertIsNone(tenant.b2b_upsell_category)
        tenant.save()
        tenant.refresh_from_db()
        self.assertIsNone(tenant.b2b_upsell_category)

    def test_b2b_upsell_category_set_null_on_delete(self) -> None:
        """Deleting the linked category sets b2b_upsell_category to NULL."""
        tenant = Tenant.load()
        cat = ProductCategory.objects.create(tenant=tenant, name="Upsell Test", slug="upsell-test")
        tenant.b2b_upsell_category = cat
        tenant.save()
        tenant.refresh_from_db()
        self.assertEqual(tenant.b2b_upsell_category, cat)

        cat.delete()
        tenant.refresh_from_db()
        self.assertIsNone(tenant.b2b_upsell_category)

    def test_data_migration_strips_bestellen_prefix(self) -> None:
        """Data migration logic strips 'bestellen.' prefix and sets mode to module."""
        import importlib

        mod = importlib.import_module("core.migrations.0018_migrate_domain_data")

        tenant = Tenant.load()
        Tenant.objects.filter(pk=tenant.pk).update(
            domain="bestellen.koekenhuis.example",
            hosting_mode=Tenant.HOSTING_FULL,
        )

        mod.migrate_domain_data(type(tenant)._meta.apps, None)

        tenant.refresh_from_db()
        self.assertEqual(tenant.domain, "koekenhuis.example")
        self.assertEqual(tenant.hosting_mode, Tenant.HOSTING_MODULE)
