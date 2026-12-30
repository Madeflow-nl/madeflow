"""Tabs achter een feature-vlag verschijnen alleen als die vlag aan staat.

Niet alleen in de zijbalk maar ook op de URL: een eerlijk menu met een open
achterdeur belooft nog steeds iets wat er niet is. De Deegpotten-tab is de
eerste die dit gebruikt.
"""

from __future__ import annotations

from django.test import override_settings
from django.urls import reverse

from core.test_base import TwoTenantTestCase


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class DeegpottenTabZichtbaarheidTests(TwoTenantTestCase):
    """De vlag is de voordeur, ook voor wie de URL intypt."""

    def _url(self, tab: str = "deegpotten") -> str:
        return reverse("core:settings_tab", kwargs={"tab": tab})

    def test_tab_staat_niet_in_de_zijbalk_zonder_vlag(self) -> None:
        resp = self.client.get(self._url("uitstraling"))
        self.assertNotContains(resp, "Deegpotten")

    def test_tab_staat_in_de_zijbalk_met_vlag(self) -> None:
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        resp = self.client.get(self._url("uitstraling"))
        self.assertContains(resp, "Deegpotten")

    def test_url_zonder_vlag_stuurt_terug(self) -> None:
        """Een eerlijke zijbalk is niet genoeg; de URL moet ook dicht."""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 302)

    def test_url_met_vlag_opent(self) -> None:
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Nog geen deegpotten")
