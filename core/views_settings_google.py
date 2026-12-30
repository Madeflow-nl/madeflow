"""Settings-tab view voor de Google Business Profile-koppeling.

Toont de koppelstatus (account, laatste sync, fout), een koppel/ontkoppel-actie
en per afhaallocatie een dropdown om het bijbehorende Google-profiel te kiezen.
Auth (OWNER-gate) wordt op de SettingsRouterView afgehandeld, niet hier.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from django.contrib import messages
from django.http import HttpRequest
from django.utils.translation import gettext as _

from core.forms import GoogleLocationMappingForm
from core.views_settings_base import SettingsTabView

if TYPE_CHECKING:
    from core.models import GoogleBusinessConfig, Tenant


class GoogleSettingsView(SettingsTabView):
    tab_slug = "google"

    def _get_config(self, tenant: Tenant) -> GoogleBusinessConfig | None:
        from core.models import GoogleBusinessConfig

        return cast(
            "GoogleBusinessConfig | None",
            GoogleBusinessConfig.objects.for_tenant(tenant).first(),
        )

    def _google_locations(self, config: GoogleBusinessConfig | None) -> list[dict[str, str]]:
        if not config:
            return []
        locations = (config.credentials or {}).get("locations", [])
        return locations if isinstance(locations, list) else []

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        config = self._get_config(tenant)
        google_locations = self._google_locations(config)
        form = GoogleLocationMappingForm(tenant=tenant, google_locations=google_locations)
        return {
            "google_config": config,
            "google_connected": bool(config and config.is_active),
            "google_has_error": bool(config and config.last_error),
            "google_account_name": (
                (config.credentials or {}).get("account_name", "") if config else ""
            ),
            "mapping_form": form,
            "has_google_locations": bool(google_locations),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        config = self._get_config(tenant)

        # Ontkoppelen: presence-check op de submit-knopnaam (geen waarde-lookup
        # van user-data; alleen welke knop is ingedrukt). Wist tokens + mapping.
        if "disconnect" in request.POST:
            self._disconnect(tenant, config)
            messages.success(request, _("Google-koppeling verwijderd."))
            return "handled"

        form = GoogleLocationMappingForm(
            request.POST,
            tenant=tenant,
            google_locations=self._google_locations(config),
        )
        if not form.is_valid():
            for _field, errs in form.errors.items():
                for err in errs:
                    messages.error(request, str(err))
            return "handled"

        form.save()
        return None

    def _disconnect(self, tenant: Tenant, config: GoogleBusinessConfig | None) -> None:
        from orders.models import PickupLocation

        if config:
            config.credentials = {}
            config.is_active = False
            config.last_error = ""
            config.save(update_fields=["credentials", "is_active", "last_error", "updated_at"])
        PickupLocation.objects.for_tenant(tenant).update(google_location_name="")
