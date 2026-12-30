"""Tests voor de Producten settings-tab (Django Form-pad).

COMMIT_3 van PLAN_TEKST_OP_PRODUCT: dekt GET-render, valid POST, invalid POST,
en tenant-isolatie (TwoTenantTestCase). De tab is server-rendered (Django Form),
conform bestaande tenant-settings-conventie -- zie ADR-0002 voor de paddiscussie
en de feature-doc voor de scheiding tussen settings (Form) en product-write (DRF).
"""

from __future__ import annotations

from django.urls import reverse

from core.test_base import MadeFlowTestCase, TwoTenantTestCase


class ProductenSettingsViewTests(MadeFlowTestCase):
    """GET + POST flow voor de Producten-tab."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "producten"})

    def test_get_renders_tab(self) -> None:
        """GET levert 200 + de tab-naam in de page."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # Sidebar bevat de tab-label.
        self.assertContains(response, "Producten")
        # Form-veld is gerendered.
        self.assertContains(response, "default_custom_text_max_chars")

    def test_post_valid_updates_tenant(self) -> None:
        """Valid POST zet tenant-default + redirect."""
        response = self.client.post(self.url, {"default_custom_text_max_chars": "50"})
        self.assertEqual(response.status_code, 302)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.default_custom_text_max_chars, 50)

    def test_post_invalid_zero_rejects(self) -> None:
        """0 valt onder MinValueValidator(1) en wordt afgewezen."""
        original = self.tenant.default_custom_text_max_chars
        response = self.client.post(self.url, {"default_custom_text_max_chars": "0"})
        self.assertEqual(response.status_code, 302)  # redirect + message
        self.tenant.refresh_from_db()
        # Tenant niet gewijzigd.
        self.assertEqual(self.tenant.default_custom_text_max_chars, original)

    def test_post_invalid_above_max_rejects(self) -> None:
        """501 valt boven MaxValueValidator(500) en wordt afgewezen."""
        original = self.tenant.default_custom_text_max_chars
        response = self.client.post(self.url, {"default_custom_text_max_chars": "501"})
        self.assertEqual(response.status_code, 302)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.default_custom_text_max_chars, original)

    def test_post_invalid_text_rejects(self) -> None:
        """Niet-numeriek faalt op IntegerField-coercion."""
        original = self.tenant.default_custom_text_max_chars
        response = self.client.post(self.url, {"default_custom_text_max_chars": "abc"})
        self.assertEqual(response.status_code, 302)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.default_custom_text_max_chars, original)


class ProductenSettingsTenantIsolationTests(TwoTenantTestCase):
    """Tenant A kan tenant B's instelling niet aanpassen."""

    def test_other_tenant_setting_unchanged(self) -> None:
        """Tenant A POST naar /settings/producten/ raakt alleen tenant A, niet B."""
        url = reverse("core:settings_tab", kwargs={"tab": "producten"})
        original_other = self.other_tenant.default_custom_text_max_chars
        # self.client is ingelogd als tenant A user (zie test_base).
        self.client.post(url, {"default_custom_text_max_chars": "99"})
        self.other_tenant.refresh_from_db()
        self.assertEqual(self.other_tenant.default_custom_text_max_chars, original_other)
