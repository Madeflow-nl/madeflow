"""Tests voor BrandKit pakbon-sortering velden + get_packbon_sort_settings helper."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings

from branding.models import BrandKit
from branding.services_packbon import get_packbon_sort_settings
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


class BrandKitSortFieldDefaultsTest(MadeFlowTestCase):
    """4 nieuwe sortering-velden hebben juiste defaults na BrandKit.load."""

    def test_default_sort_strategy_is_sku(self) -> None:
        kit = BrandKit.load(self.tenant)
        self.assertEqual(kit.packbon_sort_strategy, "sku")

    def test_default_sort_direction_is_asc(self) -> None:
        kit = BrandKit.load(self.tenant)
        self.assertEqual(kit.packbon_sort_direction, "asc")

    def test_default_group_by_category_is_false(self) -> None:
        kit = BrandKit.load(self.tenant)
        self.assertFalse(kit.packbon_group_by_category)

    def test_default_show_sort_info_is_true(self) -> None:
        kit = BrandKit.load(self.tenant)
        self.assertTrue(kit.packbon_show_sort_info)


class BrandKitSortFieldValidationTest(MadeFlowTestCase):
    """full_clean() weigert ongeldige choice-waarden (fail-closed model-check)."""

    def test_invalid_sort_strategy_fails_full_clean(self) -> None:
        kit = BrandKit.load(self.tenant)
        kit.packbon_sort_strategy = "bogus"
        with self.assertRaises(ValidationError):
            kit.full_clean()

    def test_invalid_sort_direction_fails_full_clean(self) -> None:
        kit = BrandKit.load(self.tenant)
        kit.packbon_sort_direction = "sideways"
        with self.assertRaises(ValidationError):
            kit.full_clean()


class BrandKitSortSettingsTenantIsolationTest(TwoTenantTestCase):
    """Twee tenants hebben onafhankelijke sort-settings (anti-leak)."""

    @override_settings(BRANDKIT_ENABLED=True)
    def test_sort_settings_isolated_per_tenant(self) -> None:
        kit_a = BrandKit.load(self.tenant)
        kit_a.packbon_sort_strategy = "name"
        kit_a.packbon_sort_direction = "desc"
        kit_a.save()

        kit_b = BrandKit.load(self.other_tenant)
        kit_b.packbon_sort_strategy = "qty"
        kit_b.packbon_sort_direction = "asc"
        kit_b.save()

        settings_a = get_packbon_sort_settings(self.tenant)
        settings_b = get_packbon_sort_settings(self.other_tenant)

        self.assertEqual(settings_a["strategy"], "name")
        self.assertEqual(settings_a["direction"], "desc")
        self.assertEqual(settings_b["strategy"], "qty")
        self.assertEqual(settings_b["direction"], "asc")


class GetPackbonSortSettingsHelperTest(MadeFlowTestCase):
    """Helper-gedrag onder verschillende flag/tenant-condities."""

    @override_settings(BRANDKIT_ENABLED=False)
    def test_returns_defaults_when_brandkit_disabled(self) -> None:
        kit = BrandKit.load(self.tenant)
        kit.packbon_sort_strategy = "qty"
        kit.packbon_sort_direction = "desc"
        kit.save()

        result = get_packbon_sort_settings(self.tenant)

        self.assertEqual(result["strategy"], "sku")
        self.assertEqual(result["direction"], "asc")
        self.assertFalse(result["group_by_category"])
        self.assertTrue(result["show_sort_info"])

    @override_settings(BRANDKIT_ENABLED=True)
    def test_returns_defaults_when_tenant_none(self) -> None:
        result = get_packbon_sort_settings(None)
        self.assertEqual(result["strategy"], "sku")
        self.assertEqual(result["direction"], "asc")

    @override_settings(BRANDKIT_ENABLED=True)
    def test_reads_brandkit_when_enabled(self) -> None:
        kit = BrandKit.load(self.tenant)
        kit.packbon_sort_strategy = "name"
        kit.packbon_sort_direction = "desc"
        kit.packbon_group_by_category = True
        kit.packbon_show_sort_info = False
        kit.save()

        result = get_packbon_sort_settings(self.tenant)

        self.assertEqual(result["strategy"], "name")
        self.assertEqual(result["direction"], "desc")
        self.assertTrue(result["group_by_category"])
        self.assertFalse(result["show_sort_info"])


class TestRunRegisteredCheck(TestCase):
    """Smoke: tests laden zonder import-error."""

    def test_helper_is_importable(self) -> None:
        from branding.services_packbon import get_packbon_sort_settings

        self.assertTrue(callable(get_packbon_sort_settings))
