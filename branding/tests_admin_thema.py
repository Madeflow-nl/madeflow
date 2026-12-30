"""De goudkleur van website-thema en winkelweergave is in Django-admin in te stellen."""

from __future__ import annotations

from django.contrib.admin.sites import site
from django.test import TestCase

from branding.models import BrandKit


class BrandKitAdminThemaTests(TestCase):
    def test_alleen_goud_in_de_admin(self) -> None:
        fieldsets = site._registry[BrandKit].fieldsets or ()
        velden = [veld for _naam, opties in fieldsets for veld in opties["fields"]]
        self.assertIn("theme_color_highlight", velden)
        # De warme kleur is leesbare tekst zonder contrastbewaking: niet vrij in te vullen.
        self.assertNotIn("theme_color_warm", velden)
