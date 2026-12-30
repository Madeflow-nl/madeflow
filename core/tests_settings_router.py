"""Smoke tests for the settings router.

Verifies that every tab slug resolves to a view and returns 200.
Acts as a safety net during the SettingsView dismantlement (Tier 2.9).
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.test_base import MadeFlowTestCase
from core.views_settings_base import SettingsTabView


class SettingsRouterSmokeTest(MadeFlowTestCase):
    """Every registered settings tab should return HTTP 200 on GET."""

    def test_all_tabs_return_200(self) -> None:
        # Tabs achter een feature-vlag geven zonder die vlag bewust een redirect
        # (zie DeegpottenTabZichtbaarheidTests). Hier gaat het om de router, dus
        # staan alle vlaggen aan.
        for veld in {
            tab["feature"]
            for groep in SettingsTabView.SETTINGS_SIDEBAR
            for tab in groep["tabs"]
            if "feature" in tab
        }:
            setattr(self.tenant, veld, True)
        self.tenant.save()

        for tab in SettingsTabView.VALID_TABS:
            url = reverse("core:settings_tab", kwargs={"tab": tab})
            response = self.client.get(url)
            self.assertEqual(
                response.status_code,
                200,
                f"Tab '{tab}' returned {response.status_code}",
            )

    def test_invalid_tab_redirects_to_default(self) -> None:
        url = reverse("core:settings_tab", kwargs={"tab": "nonexistent"})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)

    def test_settings_root_returns_200(self) -> None:
        url = reverse("core:settings")
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_get_print_redirects_permanent_to_pakbon(self) -> None:
        # Backwards-compat na slug-rename print -> pakbon.
        response = self.client.get("/settings/print/")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "/settings/pakbon/")

    def test_post_print_redirects_permanent_to_pakbon(self) -> None:
        response = self.client.post("/settings/print/", data={"foo": "bar"})
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "/settings/pakbon/")

    def test_settings_sidebar_shows_pakbon_label(self) -> None:
        response = self.client.get("/settings/pakbon/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pakbon")


class SettingsSidebarMedewerkersLinkTest(MadeFlowTestCase):
    """De Medewerkers-tab is het enige sidebar-item met min_role_level.

    Superusers en demo-tenants hebben request.staff=None (BackofficeLoginRequiredMixin
    bypass), dus de sidebar moet gaten op de staff_level-contextvariabele, niet op
    request.staff.role_level. Regressie: de link was onzichtbaar voor superusers.
    """

    def test_owner_sees_medewerkers_link(self) -> None:
        response = self.client.get("/settings/bedrijf/")
        self.assertContains(response, 'href="/settings/medewerkers/"')

    def test_superuser_sees_medewerkers_link(self) -> None:
        User.objects.create_superuser(
            username="admin",
            password="adminpass",
            email="admin@example.com",
        )
        superuser_client = Client()
        superuser_client.login(username="admin", password="adminpass")
        response = superuser_client.get("/settings/bedrijf/")
        self.assertContains(response, 'href="/settings/medewerkers/"')


class OAuthResultToastTest(MadeFlowTestCase):
    """De OAuth-callback-redirect (?koppeling/?status) toont een toast op de
    facturatie-tab, omdat de callback zelf cross-domain geen melding kan tonen."""

    def test_success_param_shows_toast(self) -> None:
        response = self.client.get("/settings/facturatie/?koppeling=moneybird&status=gelukt")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Moneybird succesvol gekoppeld!")

    def test_error_param_shows_toast(self) -> None:
        response = self.client.get("/settings/facturatie/?koppeling=exact&status=mislukt")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Exact Online koppeling is mislukt")

    def test_no_param_no_toast(self) -> None:
        response = self.client.get("/settings/facturatie/")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "succesvol gekoppeld")

    def test_invalid_param_no_toast(self) -> None:
        """Onbekende provider-waarde -> fail-closed, geen toast (geen echo van input)."""
        response = self.client.get("/settings/facturatie/?koppeling=evil&status=gelukt")
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "gekoppeld")
