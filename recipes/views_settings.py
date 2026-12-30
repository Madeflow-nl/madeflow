"""Settings tab views for the recipes app."""

from __future__ import annotations

from django.http import HttpRequest

from core.views_settings_base import SettingsTabView


class ReceptcategorieenSettingsView(SettingsTabView):
    """Receptcategorieën-tab in instellingen.

    CRUD draait via de bestaande API-endpoints in recipes/views/category_api.py
    (categoryManager Alpine-component fetcht en muteert daar). De tab heeft geen
    eigen form-POST.
    """

    tab_slug = "receptcategorieen"

    def handle_post(self, request: HttpRequest) -> str | None:
        return None
